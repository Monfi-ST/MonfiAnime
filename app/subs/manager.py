"""Subtítulos ES externos sincronizados con el vídeo que se reproduce.

Al llamar a /resolve se lanza un trabajo en segundo plano: buscar subs ES → descargar el mejor
→ referencia inglesa del propio vídeo (AnimeTosho, o ffmpeg desde el enlace de RD; si no hay
pista inglesa, su audio) → alass. Si no hay sub ES humano, se traduce la pista inglesa
(`translate/`). Si el vídeo ya trae una pista española (AnimeTosho o ffprobe), no se traduce
y se ofrece esa pista. Todo queda en `data/subs/<infohash>_<s>_<ep>/`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlparse

import httpx

from app.meta.kitsu import AnimeMeta
from app.parsing.release import parse_release
from app.subs import animetosho, tools
from app.subs.opensubtitles import OpenSubtitles, OpenSubtitlesError, SubCandidate
from app.subs.translate.service import TranslationService
from app.subs.translate.subtext import SubText

log = logging.getLogger(__name__)
EARLY_S = 180  # con estos segundos de subs ya leídos se empieza a traducir
REF_CANDIDATES = 4  # pistas inglesas que se comparan como referencia
# Menos líneas de diálogo que esto = la pista inglesa solo trae carteles y canciones (un
# episodio normal tiene 220-350; las de carteles de [YURI] Chuunibyou BD, 10-47).
MIN_DIALOGUE = 80

MAX_DOWNLOAD_TRIES = 3  # candidatos que se prueban si falla la descarga del mejor


def filename_from_url(url: str) -> str:
    return unquote(PurePosixPath(urlparse(url).path).name)


def rank_subs(
    cands: list[SubCandidate], filename: str, ep: int | None, season: int | None = None
) -> list[SubCandidate]:
    """Primero coincidencia por hash y episodio correcto; luego el que se parezca más al
    fichero que se ve (grupo, resolución, palabras del nombre); humanos antes que IA;
    luego descargas."""
    video = parse_release(filename)
    vtok = set(video.raw.lower().replace(".", " ").replace("_", " ").split())

    def key(c: SubCandidate) -> tuple:
        rel = parse_release(c.release)
        wrong_ep = ep is not None and bool(rel.episodes) and not rel.has_episode(ep)
        wrong_season = season is not None and c.season not in (None, season)
        same_group = bool(video.group and rel.group and video.group.lower() == rel.group.lower())
        same_res = bool(video.resolution and video.resolution == rel.resolution)
        stok = set(c.release.lower().replace(".", " ").replace("_", " ").split())
        overlap = len(vtok & stok) / (len(vtok | stok) or 1)
        return (
            not c.hash_match, wrong_ep, wrong_season, not same_group, not same_res,
            c.ai, -overlap, -c.downloads,
        )  # fmt: skip

    return sorted(cands, key=key)


@dataclass
class Job:
    key: str
    dir: Path
    infohash: str
    ep: int | None
    season: int | None
    url: str
    filename: str
    candidates: list[SubCandidate] = field(default_factory=list)
    best: SubCandidate | None = None
    searched: asyncio.Event = field(default_factory=asyncio.Event)
    done: asyncio.Event = field(default_factory=asyncio.Event)
    translated: Path | None = None
    translate_done: asyncio.Event = field(default_factory=asyncio.Event)
    streams: list[dict] | None = None  # ffprobe del enlace (se reutiliza para la referencia)
    embedded_es: tuple[str, int, str | None] | None = None  # (origen, pista, extensión)
    embedded: Path | None = None  # la pista española incluida, como SRT
    embedded_done: asyncio.Event = field(default_factory=asyncio.Event)
    early_context: str = ""  # si no está vacío, se traduce según se va leyendo
    task: asyncio.Task | None = None

    def orig_path(self, c: SubCandidate) -> Path:
        return self.dir / f"{c.source}-{c.id}.orig.srt"

    def sync_path(self, c: SubCandidate) -> Path:
        return self.dir / f"{c.source}-{c.id}.sync.srt"

    @property
    def embedded_path(self) -> Path:
        return self.dir / "embedded.es.srt"

    def find(self, cand_id: str) -> SubCandidate | None:
        return next((c for c in self.candidates if f"{c.source}-{c.id}" == cand_id), None)

    @property
    def has_human(self) -> bool:
        return any(not c.ai for c in self.candidates)


class _Early:
    """Traduce los subs ingleses según se van leyendo del vídeo, sin esperar al final."""

    def __init__(self, manager: SubsManager, job: Job) -> None:
        self.manager, self.job = manager, job
        self.loop = asyncio.get_running_loop()
        self.latest: tuple[dict[int, str], float] | None = None
        self.stopped = False
        self.task: asyncio.Task | None = None

    def on_part(self, texts: dict[int, str], until: float) -> None:  # desde el hilo que lee
        if self.job.early_context and until >= EARLY_S and not self.stopped:
            self.loop.call_soon_threadsafe(self._new, texts, until)

    def _new(self, texts: dict[int, str], until: float) -> None:
        self.latest = (texts, until)
        if self.task is None and not self.stopped:
            self.task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        while self.latest and not self.stopped:
            (texts, until), self.latest = self.latest, None
            score, text = max((tools.dialogue_score(x.encode()), x) for x in texts.values())
            per_min = MIN_DIALOGUE / 24 / 2  # la mitad del mínimo: puede haber un opening
            if score >= per_min * until / 60:  # si no, es la pista de los carteles
                await self.manager.translation.translate_part(
                    text, until, self.job.dir, self.job.early_context
                )
        self.task = None

    def stop(self) -> None:
        self.stopped = True  # lo que esté a medias acaba (translate_file espera su turno)


class SubsManager:
    def __init__(
        self,
        client: httpx.AsyncClient,
        os_client: OpenSubtitles,
        base_dir: Path,
        translation: TranslationService | None = None,
        on_tracks: Callable[[str, bool, list[str]], None] | None = None,
    ) -> None:
        self.client = client
        self.os = os_client
        self.translation = translation or TranslationService(None)
        self.on_tracks = on_tracks  # (infohash, ¿hay ES?, idiomas): caché para el ranking
        self.base_dir = Path(base_dir)
        self.jobs: dict[str, Job] = {}
        self.by_video: dict[str, str] = {}  # id de Stremio (kitsu:X:ep) → clave del trabajo
        self._heavy = asyncio.Semaphore(1)  # una extracción desde RD a la vez
        self._dl_locks: dict[str, asyncio.Lock] = {}
        # Vídeos cuyas pistas inglesas solo traen carteles: no se pueden traducir.
        self._signs_path = self.base_dir / "signs_only.json"
        try:
            self.signs_only: set[str] = set(json.loads(self._signs_path.read_text("utf-8")))
        except (OSError, ValueError):
            self.signs_only = set()

    @property
    def enabled(self) -> bool:
        return self.os.enabled or self.translation.enabled

    def offers_embedded(self, job: Job) -> bool:
        """ "ES incluido en el vídeo": pista española de texto (si falló al extraerla, no)."""
        if job.embedded_es is None or job.embedded_es[2] is None:
            return False
        return not job.embedded_done.is_set() or job.embedded is not None

    def offers_translation(self, job: Job) -> bool:
        """ "ES (traducido de EN)" solo sin sub humano, con crédito y si no se sabe ya que falló."""
        if job.has_human or job.embedded_es or not self.translation.enabled:
            return False
        if job.translate_done.is_set():
            return job.translated is not None
        return self.translation.has_credit

    def prepare(
        self,
        stremio_id: str,
        meta: AnimeMeta | Callable[[], Awaitable[AnimeMeta]],
        infohash: str,
        ep: int | None,
        season: int | None,
        url: str,
        filename: str | None = None,
    ) -> Job:
        """Registra el trabajo al momento (para que /subtitles lo encuentre aunque llegue
        enseguida) y lo lanza en segundo plano. `meta` puede ser una función que lo obtiene.
        `filename`: nombre real del fichero cuando la URL no lo lleva (TorBox)."""
        key = f"{infohash}_{season}_{ep}"
        self.by_video[stremio_id] = key
        job = self.jobs.get(key)
        if job is not None and (
            job.task is None or not job.task.done() or job.best or job.translated or job.embedded
        ):
            job.url = url  # el enlace de RD puede haber cambiado
            return job
        name = filename or filename_from_url(url)
        job = Job(key, self.base_dir / key, infohash, ep, season, url, name)
        self.jobs[key] = job
        job.task = asyncio.create_task(self._run(job, meta))
        return job

    def job_for(self, stremio_id: str, filename: str | None) -> Job | None:
        if (key := self.by_video.get(stremio_id)) and (job := self.jobs.get(key)):
            return job
        if filename:
            name = PurePosixPath(filename).name.lower()
            for job in reversed(list(self.jobs.values())):
                if job.filename.lower() == name:
                    return job
        return None

    async def _run(self, job: Job, meta: AnimeMeta | Callable[[], Awaitable[AnimeMeta]]) -> None:
        try:
            if callable(meta):
                meta = await meta()
            # /subtitles espera a `searched`: para entonces ya se sabe si hay pista ES.
            await asyncio.gather(self._search(job, meta), self._detect_embedded(job))
            job.searched.set()
            await self._download_best(job)
            if job.embedded_es is not None:
                await self._extract_embedded(job)
            elif not job.has_human and self.translation.enabled:
                await self._translate(job, meta)
            job.embedded_done.set()
            job.translate_done.set()
            if job.best is not None:
                await self._sync(job)
        except Exception:
            log.exception("Subs %s: error inesperado", job.key)
        finally:
            job.searched.set()
            job.embedded_done.set()
            job.translate_done.set()
            job.done.set()

    async def _search(self, job: Job, meta: AnimeMeta) -> None:
        try:
            cands = (
                await self.os.search(meta.titles, job.ep, meta.season, meta.is_movie)
                if self.os.enabled
                else []
            )
        except (OpenSubtitlesError, httpx.HTTPError) as e:
            log.warning("Subs %s: búsqueda falló: %s", job.key, e)
            cands = []
        job.candidates = rank_subs(cands, job.filename, job.ep, meta.season)
        log.info(
            "Subs %s: %d candidatos ES para %s%s",
            job.key, len(cands), job.filename,
            f" (mejor: {job.candidates[0].release})" if cands else "",
        )  # fmt: skip

    async def _download_best(self, job: Job) -> None:
        for c in job.candidates[:MAX_DOWNLOAD_TRIES]:
            if await self.ensure_orig(job, c):
                job.best = c
                return

    async def ensure_orig(self, job: Job, c: SubCandidate) -> Path | None:
        """Descarga (si no está en disco) y normaliza a SRT UTF-8 el subtítulo original."""
        path = job.orig_path(c)
        lock = self._dl_locks.setdefault(str(path), asyncio.Lock())
        async with lock:
            if path.exists():
                return path
            try:
                data = await self.os.download(c.id)
            except (OpenSubtitlesError, httpx.HTTPError) as e:
                log.warning("Subs %s: descarga de %s falló: %s", job.key, c.id, e)
                return None
            job.dir.mkdir(parents=True, exist_ok=True)
            try:
                await asyncio.to_thread(tools.to_srt, data, path)
            except tools.ToolError as e:
                log.warning("Subs %s: no se pudo convertir %s: %s", job.key, c.id, e)
                return None
            return path

    async def _detect_embedded(self, job: Job) -> None:
        """¿Trae el vídeo una pista española? AnimeTosho (si lo tiene) o ffprobe del enlace
        (solo lee la cabecera: 1-3 s)."""
        if job.embedded_path.exists():
            job.embedded_es, job.embedded = ("disco", -1, ".srt"), job.embedded_path
            return
        try:
            tracks = await animetosho.file_tracks(self.client, job.infohash, job.filename)
            if tracks is not None:
                if (hit := animetosho.spanish_track(tracks)) is not None:
                    job.embedded_es = ("animetosho", *hit)
                langs = [
                    (a.get("info") or {}).get("lang") or "?"
                    for a in tracks
                    if a.get("type") == "subtitle"
                ]
                self._tracks_seen(job, hit is not None, langs)
                return
        except (httpx.HTTPError, ValueError) as e:
            log.info("Subs %s: AnimeTosho no disponible: %s", job.key, e)
        try:
            job.streams = await asyncio.to_thread(tools.probe_streams, job.url)
        except tools.ToolError as e:
            log.info("Subs %s: ffprobe falló: %s", job.key, e)
            return
        if (hit := tools.pick_spanish(job.streams)) is not None:
            job.embedded_es = ("ffprobe", *hit)
        self._tracks_seen(job, *tools.es_summary(job.streams))

    def _tracks_seen(self, job: Job, has_es: bool, langs: list[str]) -> None:
        if self.on_tracks is not None:
            self.on_tracks(job.infohash, has_es, langs)

    async def _extract_embedded(self, job: Job) -> None:
        """La pista española incluida, a SRT (para listarla con un nombre claro). No se
        traduce nada: el vídeo ya trae español."""
        assert job.embedded_es is not None
        source, track, ext = job.embedded_es
        log.info("Subs %s: el vídeo trae subs ES (%s); no se traduce", job.key, source)
        if job.embedded is not None or ext is None:
            return
        job.dir.mkdir(parents=True, exist_ok=True)
        tmp = job.dir / f"tmp.embedded{ext}"
        try:
            if source == "animetosho":
                data = await animetosho.download_track(self.client, track)
            else:
                async with self._heavy:
                    await asyncio.to_thread(tools.extract, job.url, track, tmp)
                data = tmp.read_bytes()
            if ext == ".ass":  # ffmpeg dejaría <font>/{\an8}: mismo aplanado que la traducción
                srt = SubText.parse(tools.decode_text(data)).to_srt()
                job.embedded_path.write_text(srt, encoding="utf-8", newline="")
            else:
                await asyncio.to_thread(tools.to_srt, data, job.embedded_path)
            job.embedded = job.embedded_path
        except (tools.ToolError, httpx.HTTPError, OSError, ValueError) as e:
            log.warning("Subs %s: no pude extraer la pista ES incluida: %s", job.key, e)
        finally:
            tmp.unlink(missing_ok=True)

    async def _translate(self, job: Job, meta: AnimeMeta) -> None:
        if (cached := self.translation.cached(job.dir)) is not None:
            job.translated = cached
            return
        self.translation.warm()  # la IA se enciende mientras se saca la pista
        context = f"Subtitles of the anime {' / '.join(meta.titles[:2])}. Casual spoken dialogue."
        job.early_context = context
        try:
            # Con un sub de IA que sincronizar, la referencia puede acabar siendo el audio.
            ref = await self._reference(job, audio=job.best is not None)
        except tools.ToolError as e:
            log.warning("Subs %s: sin referencia para traducir: %s", job.key, e)
            return
        if ref is None or ref.suffix not in (".ass", ".srt"):
            log.info("Subs %s: el vídeo no tiene subs ingleses de texto; no se traduce", job.key)
            return
        job.translated = await self.translation.translate_file(ref, job.dir, context)

    async def _reference(self, job: Job, audio: bool = True) -> Path | None:
        """Pista inglesa del vídeo (o su audio, si `audio`) en disco; reutiliza la que haya."""
        for name in ("ref.ass", "ref.srt", "ref.mka"):
            if (job.dir / name).exists():
                return job.dir / name
        job.dir.mkdir(parents=True, exist_ok=True)
        try:
            hit = await animetosho.english_track(self.client, job.infohash, job.filename)
            if hit:
                data, ext = hit
                path = job.dir / f"ref{ext}"
                path.write_bytes(data)
                return path
        except (httpx.HTTPError, ValueError) as e:
            log.info("Subs %s: AnimeTosho no disponible: %s", job.key, e)
        async with self._heavy:
            streams = job.streams or await asyncio.to_thread(tools.probe_streams, job.url)
            english = tools.english_text_tracks(streams)[:REF_CANDIDATES]
            if english and job.infohash not in self.signs_only:
                if (ref := await self._english_reference(job, english)) is not None:
                    return ref
            if audio and (index := tools.pick_audio(streams)) is not None:
                path = job.dir / "ref.mka"
                log.info("Subs %s: sin pista inglesa; extrayendo audio %d", job.key, index)
            else:
                return None
            tmp = path.with_name("tmp" + path.suffix)
            t0 = time.monotonic()
            await asyncio.to_thread(tools.extract, job.url, index, tmp)
            shutil.move(tmp, path)
            log.info("Subs %s: extraído en %.0f s", job.key, time.monotonic() - t0)
            return path

    async def _english_reference(self, job: Job, tracks: list[tuple[int, str]]) -> Path | None:
        """Saca todas las pistas inglesas de una vez y se queda con la que tiene diálogo (hay
        releases cuya primera pista inglesa solo trae carteles y canciones)."""
        outs = [(i, job.dir / f"tmp.ref{n}{ext}") for n, (i, ext) in enumerate(tracks)]
        log.info("Subs %s: extrayendo pistas inglesas %s", job.key,
                 ", ".join(str(i) for i, _ in tracks))  # fmt: skip
        t0 = time.monotonic()
        early = _Early(self, job)
        try:
            await asyncio.to_thread(tools.extract_many, job.url, outs, early.on_part)
            scored = [(tools.dialogue_score(p.read_bytes()), -n, p)
                      for n, (_, p) in enumerate(outs) if p.exists()]  # fmt: skip
            if not scored:
                raise tools.ToolError("ffmpeg no sacó ninguna pista")
            score, neg, best = max(scored)
            if score < MIN_DIALOGUE:
                log.warning("Subs %s: las pistas inglesas solo traen carteles y canciones (%s "
                            "líneas de diálogo); no se puede traducir", job.key,
                            [s for s, _, _ in scored])  # fmt: skip
                self.signs_only.add(job.infohash)
                self._signs_path.parent.mkdir(parents=True, exist_ok=True)
                self._signs_path.write_text(json.dumps(sorted(self.signs_only)), "utf-8")
                return None
            path = job.dir / ("ref" + best.suffix)
            shutil.move(best, path)
        finally:
            early.stop()
            for _, p in outs:
                p.unlink(missing_ok=True)
        others = {tracks[-n][0]: s for s, n, _ in scored if n != neg}
        log.info("Subs %s: extraído en %.0f s; pista %d con %d líneas de diálogo%s", job.key,
                 time.monotonic() - t0, tracks[-neg][0], score,
                 f" (otras: {others})" if others else "")  # fmt: skip
        return path

    async def _sync(self, job: Job) -> None:
        c = job.best
        assert c is not None
        out = job.sync_path(c)
        if out.exists():
            return
        try:
            ref = await self._reference(job)
            if ref is None:
                log.warning("Subs %s: el vídeo no tiene ni subs ingleses ni audio", job.key)
                return
            tmp = out.with_name("tmp.sync.srt")
            summary = await asyncio.to_thread(tools.alass, ref, job.orig_path(c), tmp)
            shutil.move(tmp, out)
            if ref.suffix == ".mka":  # el audio pesa; los subs de referencia se guardan
                ref.unlink(missing_ok=True)
            log.info(
                "Subs %s: sincronizado contra %s: %s", job.key, ref.name, summary or "sin cambios"
            )
        except tools.ToolError as e:
            log.warning("Subs %s: sincronización falló: %s", job.key, e)

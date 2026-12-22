"""Traducir una pista de referencia con los backends configurados, en orden (el primero que
funcione: IA local, luego DeepL) y llevar la cuenta del crédito de los que tienen límite."""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

import httpx

from app import config
from app.subs.tools import decode_text
from app.subs.translate import TranslateError, Translator, Usage
from app.subs.translate.subtext import MARK, SubText

log = logging.getLogger(__name__)

MARGIN = 1.10  # no se intenta si el crédito no llega para lo estimado + 10 %


class TranslationService:
    def __init__(
        self,
        translator: Translator | list[Translator] | None,
        warn_pct: float | None = None,
    ) -> None:
        if isinstance(translator, list):
            self.translators = [t for t in translator if t is not None]
        else:
            self.translators = [translator] if translator is not None else []
        self.warn_pct = config.TRANSLATE_WARN_PCT if warn_pct is None else warn_pct
        self.usage: Usage | None = None  # del primer backend con límite (DeepL)
        self.progress: dict[str, tuple[int, int]] = {}  # carpeta → (hechas, total)
        # Traducción a medias que ya se puede ir viendo: carpeta → (fichero, segundo hasta el
        # que está traducido). Lo de después va en inglés hasta que se completa.
        self.live: dict[str, tuple[Path, float]] = {}
        # Líneas ya traducidas de un trabajo en curso (lo que se adelantó mientras se leía).
        self.memo: dict[str, dict[str, str]] = {}
        self._warned = False
        self._lock = asyncio.Lock()  # una traducción a la vez

    @property
    def translator(self) -> Translator | None:
        return self.translators[0] if self.translators else None

    @property
    def enabled(self) -> bool:
        return bool(self.translators)

    @property
    def name(self) -> str | None:
        return "+".join(t.name for t in self.translators) or None

    @property
    def limited(self) -> Translator | None:
        """El backend con crédito limitado (DeepL), si lo hay."""
        return next((t for t in self.translators if t.name == "deepl"), None)

    @property
    def has_credit(self) -> bool:
        if any(t.name == "local" for t in self.translators):
            return True  # la IA local no tiene límite
        return self.usage is None or self.usage.left is None or self.usage.left > 0

    def out_path(self, out_dir: Path, name: str | None = None) -> Path:
        return (
            out_dir / f"translated.{name or (self.translator.name if self.translator else 'x')}.srt"
        )

    def cached(self, out_dir: Path) -> Path | None:
        """Una traducción ya hecha (de cualquier backend) para esta carpeta."""
        for t in self.translators:
            if (p := self.out_path(out_dir, t.name)).exists():
                return p
        hits = sorted(out_dir.glob("translated.*.srt")) if out_dir.exists() else []
        return next((p for p in hits if not p.name.startswith("tmp")), None)

    def warm(self) -> None:
        """Enciende ya la IA local si es la que va a traducir (tarda ~15 s en cargar)."""
        t = self.translator
        if t is not None and hasattr(t, "warm"):
            self._warming = asyncio.ensure_future(t.warm())

    async def refresh(self) -> Usage | None:
        t = self.limited or (self.translator if len(self.translators) == 1 else None)
        if t is None:
            return None
        try:
            usage = await t.usage()
        except (TranslateError, httpx.HTTPError, KeyError, ValueError) as e:
            log.warning("Traducción: no pude leer el crédito de %s: %s", t.name, e)
            return self.usage
        if usage is not None:
            self._set(usage)
        return usage

    def _set(self, usage: Usage) -> None:
        self.usage = usage
        if not usage.limit or usage.left is None:
            return
        pct = 100 * usage.left / usage.limit
        if pct < self.warn_pct:
            if not self._warned:
                log.warning(
                    "Traducción: queda el %.1f %% del crédito de %s (%d de %d caracteres)",
                    pct, self.limited.name if self.limited else self.name, usage.left, usage.limit,
                )  # fmt: skip
            self._warned = True
        else:
            self._warned = False

    async def translate_file(self, ref: Path, out_dir: Path, context: str) -> Path | None:
        """Traduce `ref` (ASS o SRT) a `translated.<backend>.srt` (y `.ass` si es ASS).
        Reutiliza lo que ya esté en disco; None si ningún backend puede."""
        if not self.translators:
            return None
        async with self._lock:
            if (hit := self.cached(out_dir)) is not None:
                return hit
            sub = SubText.parse(decode_text(ref.read_bytes()))
            uniq = sub.unique_bodies()
            if not uniq:
                log.info("Traducción %s: la referencia no tiene texto que traducir", out_dir.name)
                return None
            estimate = sum(len(MARK.sub("", x)) for x in uniq)
            have = self.memo.setdefault(out_dir.name, {})
            try:
                for t in self.translators:
                    todo = [x for x in uniq if x not in have]
                    got = await self._try(t, todo, out_dir, context, estimate, sub)
                    if got is not None:
                        have.update(zip(todo, got, strict=True))
                        return self._write(sub, uniq, [have[x] for x in uniq], out_dir, t.name)
                return None
            finally:
                self.memo.pop(out_dir.name, None)

    async def translate_part(self, text: str, until: float, out_dir: Path, context: str) -> None:
        """Adelanta la traducción de lo que ya se ha leído del vídeo (hasta el segundo
        `until`). Solo con la IA local: con DeepL no hay prisa y cada llamada cuesta."""
        t = self.translator
        if t is None or not hasattr(t, "on_part"):
            return
        async with self._lock:
            sub = SubText.parse(text)
            have = self.memo.setdefault(out_dir.name, {})
            todo = [x for x in sub.unique_bodies() if x not in have]
            if not todo:
                return
            t.on_progress = None
            t.on_part = self._live_writer(out_dir.name, sub, out_dir, until)
            try:
                await t.translate(todo, context)
            except (TranslateError, httpx.HTTPError) as e:
                log.info("Traducción %s: no se pudo adelantar: %s", out_dir.name, e)

    async def _try(
        self, t: Translator, uniq: list[str], out_dir: Path, context: str, estimate: int,
        sub: SubText,
    ) -> list[str] | None:  # fmt: skip
        limited = t is self.limited or len(self.translators) == 1
        before = await self.refresh() if limited else None
        if before and before.left is not None and before.left < estimate * MARGIN:
            log.warning(
                "Traducción %s: no hay crédito en %s (%d restantes, estimados %d)",
                out_dir.name, t.name, before.left, estimate,
            )  # fmt: skip
            return None
        key = out_dir.name
        early = len(self.memo.get(key, {}))
        self.progress[key] = (early, early + len(uniq))
        if hasattr(t, "on_progress"):
            t.on_progress = lambda done, total: self.progress.__setitem__(
                key, (early + done, early + total)
            )
        if hasattr(t, "on_part"):
            t.on_part = self._live_writer(key, sub, out_dir)
        t0 = time.monotonic()
        try:
            got = await t.translate(uniq, context) if uniq else []
        except (TranslateError, httpx.HTTPError) as e:
            log.warning("Traducción %s: %s falló: %s", out_dir.name, t.name, e)
            return None
        finally:
            self.progress.pop(key, None)
        log.info("Traducción %s: %s en %.0f s%s", key, t.name, time.monotonic() - t0,
                 f" ({early} líneas adelantadas)" if early else "")  # fmt: skip
        if len(got) != len(uniq):
            log.warning("Traducción %s: %d líneas de %d", out_dir.name, len(got), len(uniq))
            return None
        if limited:
            after = await self.refresh()
            spent = after.used - before.used if after and before else None
            log.info(
                "Traducción %s (%s): estimados %d caracteres, gastados %s; quedan %s",
                out_dir.name, t.name, estimate, spent, after.left if after else "?",
            )  # fmt: skip
        return got

    def _live_writer(  # noqa: ANN202
        self, key: str, sub: SubText, out_dir: Path, cap: float = float("inf")
    ):
        have = self.memo.setdefault(key, {})
        path = out_dir / "live.srt"

        def part(src: list[str], got: list[str]) -> None:
            have.update(zip(src, got, strict=True))
            until = min(cap, sub.covered_until(have))
            if until <= self.live.get(key, (path, 0.0))[1]:
                return  # falta un lote anterior: nada nuevo que enseñar
            sub.apply(have)
            tmp = out_dir / "tmp.live.srt"
            try:
                out_dir.mkdir(parents=True, exist_ok=True)
                tmp.write_text(sub.to_srt(), encoding="utf-8", newline="")
                tmp.replace(path)
            except OSError:  # MPV lo está leyendo justo ahora: en el siguiente lote
                return
            self.live[key] = (path, until)

        return part

    def _write(
        self, sub: SubText, uniq: list[str], got: list[str], out_dir: Path, name: str
    ) -> Path:
        sub.apply(dict(zip(uniq, got, strict=True)))
        out_dir.mkdir(parents=True, exist_ok=True)
        out = self.out_path(out_dir, name)
        if sub.kind == "ass":
            out.with_suffix(".ass").write_text(sub.to_ass(), encoding="utf-8", newline="")
        tmp = out.with_name("tmp.translated.srt")
        tmp.write_text(sub.to_srt(), encoding="utf-8", newline="")
        tmp.replace(out)
        log.info(
            "Traducción %s con %s: %d líneas (%d distintas, %d con etiquetas perdidas)",
            out_dir.name, name, sum(e.seg is not None for e in sub.entries), len(uniq),
            sub.bad_marks,
        )  # fmt: skip
        return out

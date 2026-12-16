"""Cliente de la API REST de OpenSubtitles (búsqueda de subs ES y descarga).

Medido en vivo: 5 peticiones/s; cuenta gratuita "Sub leecher" = 20 descargas/día (se renuevan
a las 23:59:59 UTC). Buscar no gasta cupo; descargar sí (requiere login).
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime

import httpx

from app.cache import TTLCache
from app.debrid.ratelimit import RateLimiter

log = logging.getLogger(__name__)

API = "https://api.opensubtitles.com/api/v1"
USER_AGENT = "MonfiAnime v0.2"  # OpenSubtitles exige "NombreApp vVersión"


@dataclass(frozen=True)
class SubCandidate:
    source: str  # "os"
    id: str  # file_id en OpenSubtitles
    release: str
    downloads: int = 0
    hash_match: bool = False
    episode: int | None = None
    season: int | None = None
    ai: bool = False  # traducción automática / IA


class OpenSubtitlesError(Exception):
    pass


class QuotaExceeded(OpenSubtitlesError):
    pass


def _tokens(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", s.lower()))


def title_variants(title: str) -> list[str]:
    """La búsqueda de OpenSubtitles es estricta ("…: Heart Throb" no encuentra nada): el
    título, lo de antes de ":" y quitando palabras del final (mínimo 2)."""
    out = [title]
    words = title.split(":")[0].split()
    while len(words) >= 2:
        out.append(" ".join(words))
        words = words[:-1]
    return list(dict.fromkeys(out))


class OpenSubtitles:
    def __init__(
        self,
        client: httpx.AsyncClient,
        api_key: str,
        user: str = "",
        password: str = "",
        limiter: RateLimiter | None = None,
    ) -> None:
        self.client = client
        self.api_key = api_key
        self.user = user
        self.password = password
        self.limiter = limiter or RateLimiter(5, period=1.0)
        self.token: str | None = None
        self.base = API
        self.remaining: int | None = None
        self.blocked_until = 0.0  # cupo agotado: no descargar hasta esta hora (epoch)
        self._shows = TTLCache(ttl=24 * 3600)

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    async def _req(self, method: str, path: str, base: str | None = None, **kw) -> dict:
        headers = {"Api-Key": self.api_key, "User-Agent": USER_AGENT, "Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        await self.limiter.acquire()
        r = await self.client.request(method, (base or API) + path, headers=headers, **kw)
        if r.status_code >= 400:
            raise OpenSubtitlesError(f"OpenSubtitles {path}: HTTP {r.status_code} {r.text[:200]}")
        return r.json()

    async def find_show(self, titles: tuple[str, ...], is_movie: bool) -> int | None:
        """Id de la serie (o película) en OpenSubtitles para alguno de los títulos."""
        key = (titles, is_movie)
        if (hit := self._shows.get(key)) is not None:
            return hit or None
        wanted = "Movie" if is_movie else "Tvshow"
        found = 0
        for t in titles:
            full = _tokens(t)
            for v in title_variants(t):
                data = await self._req("GET", "/features", params={"query": v})
                q = _tokens(v)
                for f in data.get("data", []):
                    a = f["attributes"]
                    name = _tokens(a.get("title") or "")
                    if a.get("feature_type") == wanted and name and (q <= name <= full):
                        found = int(f["id"])
                        break
                if found:
                    break
            if found:
                break
        self._shows.set(key, found)
        return found or None

    async def search(
        self,
        titles: tuple[str, ...],
        ep: int | None,
        season: int | None,
        is_movie: bool,
        moviehash: str | None = None,
    ) -> list[SubCandidate]:
        seen: dict[str, SubCandidate] = {}
        queries: list[dict] = []
        if moviehash:
            queries.append({"moviehash": moviehash, "languages": "es"})
        show = await self.find_show(titles, is_movie)
        if show:
            q = {"languages": "es"}
            if is_movie:
                q["id"] = show
            else:
                q["parent_feature_id"] = show
                # Sin season_number: Kitsu no sabe la temporada de entradas como "Ren"
                # (OpenSubtitles la tiene como S02); la temporada solo cuenta al ordenar.
                if ep is not None:
                    q["episode_number"] = ep
            queries.append(q)
        for q in queries:
            data = await self._req("GET", "/subtitles", params=q)
            for s in data.get("data", []):
                a = s["attributes"]
                fd = a.get("feature_details") or {}
                sub_ep = fd.get("episode_number")
                if not is_movie and ep is not None and sub_ep not in (None, ep):
                    continue
                for f in a.get("files") or []:
                    fid = str(f["file_id"])
                    old = seen.get(fid)
                    seen[fid] = SubCandidate(
                        "os",
                        fid,
                        a.get("release") or f.get("file_name") or "",
                        int(a.get("download_count") or 0) + int(a.get("new_download_count") or 0),
                        bool(a.get("moviehash_match")) or (old.hash_match if old else False),
                        sub_ep,
                        fd.get("season_number"),
                        bool(a.get("ai_translated") or a.get("machine_translated")),
                    )
        return list(seen.values())

    async def _login(self) -> None:
        if not (self.user and self.password):
            return
        data = await self._req(
            "POST", "/login", json={"username": self.user, "password": self.password}
        )
        self.token = data["token"]
        if base := data.get("base_url"):
            self.base = f"https://{base}/api/v1"
        log.info("OpenSubtitles: login ok (descargas/día %s)", data["user"]["allowed_downloads"])

    async def download(self, file_id: str) -> bytes:
        if time.time() < self.blocked_until:
            raise QuotaExceeded("cupo de descargas de OpenSubtitles agotado")
        if self.token is None:
            await self._login()
        try:
            data = await self._req("POST", "/download", self.base, json={"file_id": int(file_id)})
        except OpenSubtitlesError as e:
            if "HTTP 401" in str(e) and self.user:
                self.token = None
                await self._login()
                data = await self._req(
                    "POST", "/download", self.base, json={"file_id": int(file_id)}
                )
            elif "HTTP 406" in str(e):  # cupo agotado
                self.blocked_until = time.time() + 3600
                raise QuotaExceeded(str(e)) from e
            else:
                raise
        self.remaining = data.get("remaining")
        log.info("OpenSubtitles: descargado %s (quedan %s hoy)", file_id, self.remaining)
        if self.remaining is not None and self.remaining <= 0:
            reset = data.get("reset_time_utc")
            try:
                self.blocked_until = datetime.fromisoformat(
                    reset.replace("Z", "+00:00")
                ).timestamp()
            except (AttributeError, ValueError):
                self.blocked_until = time.time() + 3600
        r = await self.client.get(data["link"])
        r.raise_for_status()
        return r.content

"""Resultados de sondeos de Real-Debrid por infohash, persistentes en sqlite con caducidad."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Iterable
from enum import StrEnum
from pathlib import Path


class ProbeStatus(StrEnum):
    CACHED = "cached"  # descargado en RD y unrestrict OK: reproducible ya
    NOT_CACHED = "not_cached"  # RD tendría que descargarlo
    BLOCKED = "blocked"  # error 35 infringing_file
    DEAD = "dead"  # magnet_error/dead/error, sin vídeo o sin el episodio
    UNAVAILABLE = "unavailable"  # error 19 persistente aun regenerando el torrent


HOUR = 3600.0
TTL = {
    ProbeStatus.CACHED: 24 * HOUR,
    ProbeStatus.NOT_CACHED: 6 * HOUR,
    ProbeStatus.UNAVAILABLE: 6 * HOUR,
    # Real-Debrid rechaza un torrent (error 35) y al rato lo acepta: visto el 24/12/2026 con
    # Judas y DKB de Koori no Jouheki 2 ep 2. Con 30 días la app lo daba por perdido.
    ProbeStatus.BLOCKED: 6 * HOUR,
    ProbeStatus.DEAD: 30 * 24 * HOUR,
}
NO_EPISODE = "No encuentro el episodio"
NO_EPISODE_TTL = 2 * HOUR
HISTORY_DAYS = 180


class ProbeStore:
    def __init__(self, path: Path | str, clock: Callable[[], float] = time.time) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS probes ("
            " infohash TEXT PRIMARY KEY, status TEXT NOT NULL,"
            " checked_at REAL NOT NULL, expires_at REAL NOT NULL, detail TEXT)"
        )
        # Nombre de cada release visto en /stream: para el historial por anime/grupo/fuente.
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS releases ("
            " infohash TEXT PRIMARY KEY, anime TEXT, name TEXT, grp TEXT, source TEXT)"
        )
        # Pistas de subtítulos reales del vídeo (ffprobe de la cabecera o AnimeTosho): no caducan.
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS tracks ("
            " infohash TEXT PRIMARY KEY, es INTEGER NOT NULL, langs TEXT, checked_at REAL NOT NULL)"
        )

        # Bloqueos guardados cuando duraban 30 días.
        self.db.execute(
            "UPDATE probes SET expires_at = checked_at + ?"
            " WHERE status = ? AND expires_at > checked_at + ?",
            (TTL[ProbeStatus.BLOCKED], ProbeStatus.BLOCKED.value, TTL[ProbeStatus.BLOCKED] + 1),
        )

    def set_tracks(self, infohash: str, has_es: bool, langs: Iterable[str] = ()) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO tracks VALUES (?, ?, ?, ?)",
            (infohash.lower(), int(has_es), ",".join(langs), self.clock()),
        )

    def tracks(self, infohashes: Iterable[str]) -> dict[str, bool]:
        """{infohash: ¿trae subs ES?} de los ya verificados."""
        hashes = [h.lower() for h in infohashes]
        out: dict[str, bool] = {}
        for i in range(0, len(hashes), 500):
            chunk = hashes[i : i + 500]
            rows = self.db.execute(
                f"SELECT infohash, es FROM tracks WHERE infohash IN ({','.join('?' * len(chunk))})",
                chunk,
            )
            out.update({h: bool(es) for h, es in rows})
        return out

    def release(self, infohash: str) -> tuple[str, str | None] | None:
        """(anime, nombre) de un release visto en /stream."""
        row = self.db.execute(
            "SELECT anime, name FROM releases WHERE infohash = ?", (infohash.lower(),)
        ).fetchone()
        return (row[0], row[1]) if row else None

    def remember(self, rows: Iterable[tuple[str, str, str, str | None, str | None]]) -> None:
        """(infohash, anime, nombre, grupo, fuente); lo ya conocido no se toca."""
        self.db.executemany(
            "INSERT OR IGNORE INTO releases VALUES (?, ?, ?, ?, ?)",
            [(h.lower(), *rest) for h, *rest in rows],
        )

    def history(self) -> list[tuple[str, str, str | None, str | None, ProbeStatus]]:
        """Último resultado de cada torrent con nombre conocido, caducado o no:
        (infohash, anime, grupo, fuente, estado)."""
        rows = self.db.execute(
            "SELECT p.infohash, r.anime, r.grp, r.source, p.status"
            " FROM probes p JOIN releases r USING (infohash)"
        )
        return [(h, a, g, s, ProbeStatus(st)) for h, a, g, s, st in rows]

    def set(self, infohash: str, status: ProbeStatus, detail: str = "") -> None:
        now, ttl = self.clock(), TTL[status]
        if status == ProbeStatus.DEAD and NO_EPISODE in detail:
            ttl = NO_EPISODE_TTL  # el torrent está bien: solo le falta ese episodio
        self.db.execute(
            "INSERT OR REPLACE INTO probes VALUES (?, ?, ?, ?, ?)",
            (infohash.lower(), status.value, now, now + ttl, detail[:500]),
        )

    def get(self, infohash: str) -> ProbeStatus | None:
        return self.get_many([infohash]).get(infohash.lower())

    def get_many(self, infohashes: Iterable[str]) -> dict[str, ProbeStatus]:
        hashes = [h.lower() for h in infohashes]
        out: dict[str, ProbeStatus] = {}
        for i in range(0, len(hashes), 500):
            chunk = hashes[i : i + 500]
            rows = self.db.execute(
                f"SELECT infohash, status FROM probes WHERE expires_at > ? "
                f"AND infohash IN ({','.join('?' * len(chunk))})",
                (self.clock(), *chunk),
            )
            out.update({h: ProbeStatus(s) for h, s in rows})
        return out

    def details(self, infohashes: Iterable[str]) -> dict[str, str]:
        """Motivo guardado de los resultados vigentes (p.ej. el error de RD)."""
        hashes = [h.lower() for h in infohashes]
        out: dict[str, str] = {}
        for i in range(0, len(hashes), 500):
            chunk = hashes[i : i + 500]
            rows = self.db.execute(
                f"SELECT infohash, detail FROM probes WHERE expires_at > ? "
                f"AND infohash IN ({','.join('?' * len(chunk))})",
                (self.clock(), *chunk),
            )
            out.update({h: d or "" for h, d in rows})
        return out

    def checked_before(self, infohashes: Iterable[str], seconds: float) -> set[str]:
        """Los que se miraron por última vez hace más de `seconds`."""
        out: set[str] = set()
        for h in infohashes:
            row = self.db.execute(
                "SELECT checked_at FROM probes WHERE infohash = ?", (h.lower(),)
            ).fetchone()
            if row is None or self.clock() - row[0] > seconds:
                out.add(h)
        return out

    def purge_expired(self) -> int:
        """Lo caducado ya no vale como estado (`get_many`), pero se guarda como historial
        durante HISTORY_DAYS."""
        cutoff = self.clock() - HISTORY_DAYS * 24 * HOUR
        return self.db.execute(
            "DELETE FROM probes WHERE expires_at <= ? AND checked_at < ?", (self.clock(), cutoff)
        ).rowcount

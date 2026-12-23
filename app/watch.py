"""Qué has visto de cada anime: episodios vistos, el minuto donde lo dejaste y por cuál vas
(data/history.json; alimenta "Seguir viendo" y la ficha).

Cada entrada: {id, title, poster, total, ep (el último que abriste), ts,
eps: {"<n>": {done, pos, dur, ts}}}. La película usa el episodio 0.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from app import config

DONE_AT = 0.85  # visto al pasar de aquí (el ending y el avance no cuentan)
MIN_RESUME = 30  # segundos: menos que esto no se considera "a medias"


def eps_of(e: dict) -> dict[int, dict]:
    """Estado por episodio. Las entradas antiguas solo guardaban el último episodio
    abierto: del 1 a ese, vistos (así lo mostraba la app)."""
    if "eps" in e:
        return {int(k): v for k, v in e["eps"].items()}
    if e.get("ep"):
        return {n: {"done": True} for n in range(1, int(e["ep"]) + 1)}
    return {}


def summary(e: dict, total: int | None = None) -> dict:
    """Por dónde vas: vistos, siguiente episodio y, si está a medias, el minuto."""
    eps = eps_of(e)
    total = total or e.get("total") or None
    done = sorted(n for n, v in eps.items() if v.get("done") and n > 0)
    partial = {n: v for n, v in eps.items() if not v.get("done") and v.get("pos", 0) >= MIN_RESUME}
    last = max(eps, key=lambda n: eps[n].get("ts", 0), default=None)
    if last in partial and last > 0:
        nxt: int | None = last  # el último que tocaste está a medias: se sigue ahí
    elif done:
        nxt = done[-1] + 1
    else:
        nxt = min((n for n in partial if n > 0), default=1)
    complete = bool(total and nxt > total)
    if complete:
        nxt = None
    resume = partial.get(nxt if nxt is not None else -1) or partial.get(0)
    return {
        "eps": {
            str(n): {k: v[k] for k in ("done", "pos", "dur") if k in v} for n, v in eps.items()
        },
        "watched": len(done),
        "total": total,
        "next": nxt,
        "complete": complete,
        "resume": {"pos": resume["pos"], "dur": resume.get("dur", 0)} if resume else None,
    }


def resume_at(e: dict, ep: int | None) -> float | None:
    """Segundo desde el que reanudar ese episodio (None = desde el principio)."""
    v = eps_of(e).get(ep or 0, {})
    pos, dur = v.get("pos", 0), v.get("dur", 0)
    if v.get("done") or pos < MIN_RESUME or (dur and dur - pos < 60):
        return None
    return max(0.0, pos - 5)


class Gone:
    """Lo que has quitado y cuándo ({id: hora}): al sincronizar con otro PC, que no vuelva."""

    KEEP_S = 180 * 86400

    def __init__(self, path: Path) -> None:
        self.path = path.with_name(path.stem + ".gone.json")

    def load(self) -> dict:
        try:
            return json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}

    def write(self, data: dict) -> None:
        old = time.time() - self.KEEP_S
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({k: t for k, t in data.items() if t > old}), "utf-8")
        tmp.replace(self.path)

    def add(self, kitsu_id: str) -> None:
        self.write(self.load() | {kitsu_id: time.time()})


class History:
    def __init__(self, path: Path = config.APP_HISTORY) -> None:
        self.path = Path(path)
        self.gone = Gone(self.path)

    def load(self) -> dict:
        try:
            return json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(self.path)

    def entry(self, kitsu_id: str) -> dict:
        return self.load().get(kitsu_id, {})

    def _update(self, kitsu_id: str, info: dict, eps: dict[int, dict] | None = None) -> dict:
        data = self.load()
        old = data.get(kitsu_id, {})
        before = eps_of(old)
        eps = before if eps is None else eps
        e = {**old, **{k: v for k, v in info.items() if v not in (None, "")}}
        e["id"] = kitsu_id
        e["eps"] = {str(n): v for n, v in sorted(eps.items())}
        e["ts"] = time.time()
        # Episodios desmarcados, con su hora: que al sincronizar no vuelvan como vistos.
        off = dict(old.get("off") or {}) | {str(n): e["ts"] for n in before if n not in eps}
        e.pop("off", None)
        if off:
            e["off"] = off
        data[kitsu_id] = e
        self._write(data)
        return e

    def save(self, kitsu_id: str, entry: dict) -> None:
        """Abriste un episodio (se guarda aunque luego no lo veas entero)."""
        self._update(kitsu_id, entry)

    def set_pos(self, kitsu_id: str, ep: int | None, pos: float, dur: float) -> bool:
        """Minuto actual de un episodio; devuelve si ya cuenta como visto."""
        eps = eps_of(self.entry(kitsu_id))
        cur = eps.get(ep or 0, {})
        done = bool(cur.get("done")) or (dur > 0 and pos / dur >= DONE_AT)
        eps[ep or 0] = {"done": done, "pos": round(pos, 1), "dur": round(dur, 1),
                        "ts": time.time()}  # fmt: skip
        self._update(kitsu_id, {}, eps)
        return done

    def mark(self, kitsu_id: str, action: str, ep: int | None, info: dict) -> dict:
        """watched | unwatched (un episodio), upto (vistos hasta ep, los de después no),
        reset (borra el progreso y lo quita de "Seguir viendo")."""
        if action == "reset":
            self.remove(kitsu_id)
            return {}
        eps = eps_of(self.entry(kitsu_id))
        now = time.time()
        n = ep or 0
        if action == "watched":
            eps[n] = {"done": True, "ts": now}
        elif action == "unwatched":
            eps.pop(n, None)
            if not eps:  # se marcó sin querer: que no se quede en "Seguir viendo"
                self.remove(kitsu_id)
                return {}
        elif action == "upto":
            eps = {k: v for k, v in eps.items() if k == 0}
            eps.update({k: {"done": True, "ts": now} for k in range(1, n + 1)})
        else:
            raise ValueError(action)
        return self._update(kitsu_id, {**info, "ep": ep}, eps)

    def remove(self, kitsu_id: str) -> None:
        data = self.load()
        if data.pop(kitsu_id, None) is not None:
            self._write(data)
            self.gone.add(kitsu_id)

    def recent(self, n: int = 30) -> list[dict]:
        items = sorted(self.load().values(), key=lambda e: -e.get("ts", 0))[:n]
        out = []
        for e in items:
            s = summary(e)
            out.append({k: e.get(k) for k in ("id", "title", "poster", "ep", "release")} | s)
        return out

"""Lo que quieres ver (data/watchlist.json), en dos listas: "Pendientes" (lo próximo) y "Algún
día" (`later`: me interesa, sin prisa). Un anime está en una de las dos, y sale solo al empezarlo.
"""

from __future__ import annotations

import time
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import config
from app.files import load_json, save_json
from app.names import with_en
from app.watch import Gone

router = APIRouter()
FIELDS = ("anilist", "title", "poster", "year", "format")


class Watchlist:
    def __init__(self, path: Path = config.APP_WATCHLIST) -> None:
        self.path = Path(path)
        self.gone = Gone(self.path)

    def load(self) -> dict:
        return load_json(self.path)

    def _write(self, data: dict) -> None:
        save_json(self.path, data)

    def add(self, kitsu_id: str, info: dict) -> None:
        data, later = self.load(), bool(info.get("later"))
        e = data.get(kitsu_id) or {}
        if not e or bool(e.get("later")) != later:  # al cambiar de lista, sube arriba
            e = e | {"id": kitsu_id, "ts": time.time(), "later": later}
        data[kitsu_id] = e | {k: info[k] for k in FIELDS if info.get(k) not in (None, "")}
        self._write(data)

    def remove(self, kitsu_id: str) -> None:
        data = self.load()
        if data.pop(kitsu_id, None) is not None:
            self._write(data)
            self.gone.add(kitsu_id)

    def items(self) -> list[dict]:
        """Lo último que apuntaste, primero."""
        return sorted(self.load().values(), key=lambda e: -e.get("ts", 0))


def watchlist(app_) -> Watchlist:  # noqa: ANN001
    if not hasattr(app_.state, "watchlist"):
        app_.state.watchlist = Watchlist()
    return app_.state.watchlist


def shown_items(request: Request) -> list[dict]:
    return [with_en(e) for e in watchlist(request.app).items()]


@router.get("/api/watchlist")
async def api_watchlist(request: Request) -> dict:
    return {"items": shown_items(request)}


@router.post("/api/watchlist")
async def api_watchlist_set(request: Request) -> JSONResponse:
    """{kitsu_id, on, later, title, poster, anilist...}: apuntar (o cambiar de lista) o quitar."""
    from app.webapp import _deny, _json, check_request

    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    body = await _json(request)
    kitsu_id = str(body.get("kitsu_id", ""))
    if not kitsu_id.isdigit():
        return JSONResponse({"error": "falta kitsu_id"}, status_code=400)
    wl = watchlist(request.app)
    if body.get("on"):
        wl.add(kitsu_id, body)
    else:
        wl.remove(kitsu_id)
    return JSONResponse({"items": shown_items(request)})

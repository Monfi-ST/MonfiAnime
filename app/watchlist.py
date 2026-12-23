"""Animes pendientes de ver (data/watchlist.json). Uno sale de la lista solo al empezarlo."""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import config
from app.watch import Gone

router = APIRouter()
FIELDS = ("anilist", "title", "poster", "year", "format")


class Watchlist:
    def __init__(self, path: Path = config.APP_WATCHLIST) -> None:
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

    def add(self, kitsu_id: str, info: dict) -> None:
        data = self.load()
        e = data.get(kitsu_id) or {"id": kitsu_id, "ts": time.time()}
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


@router.get("/api/watchlist")
async def api_watchlist(request: Request) -> dict:
    return {"items": watchlist(request.app).items()}


@router.post("/api/watchlist")
async def api_watchlist_set(request: Request) -> JSONResponse:
    """{kitsu_id, on, title, poster, anilist...}: apuntar o quitar."""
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
    return JSONResponse({"items": wl.items()})

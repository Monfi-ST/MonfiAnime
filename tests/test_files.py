"""Que lo tuyo no se pierda: ficheros cogidos, dañados o a medias."""

from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest

from app import files
from app.meta import kitsu
from app.watch import History


def test_locked_file_is_not_an_empty_history(tmp_path, monkeypatch) -> None:
    """El caso peligroso: leer "vacío" y guardar encima borraba todos los vistos."""
    h = History(tmp_path / "h.json")
    h.add_seen([{"id": str(i), "title": f"A{i}", "total": 2} for i in range(50)])
    monkeypatch.setattr(files, "WAIT_S", 0)
    real, busy = Path.read_text, {"n": 99}

    def read(self, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        if self.name == "h.json" and busy["n"] > 0:
            busy["n"] -= 1
            raise PermissionError(13, "cogido")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read)
    with pytest.raises(PermissionError):
        h.rate("1", 9)
    busy["n"] = 3  # se suelta enseguida: ni se nota
    h.rate("1", 9)
    assert len(h.load()) == 50 and h.load()["1"]["score"] == 9


def test_damaged_file_comes_back_from_the_daily_copy(tmp_path) -> None:
    p = tmp_path / "h.json"
    files.save_json(p, {"a": 1})
    files.save_json(p, {"a": 1, "b": 2})  # aquí se hace la copia de {"a": 1}
    p.write_text('{"a": 1, "b"', "utf-8")
    assert files.load_json(p) == {"a": 1}
    assert files.load_json(p) == {"a": 1} and (tmp_path / "h.json.roto").exists()


def test_copy_is_daily_and_never_of_something_broken(tmp_path) -> None:
    p, bak = tmp_path / "h.json", tmp_path / "h.json.bak"
    files.save_json(p, {"n": 1})
    files.save_json(p, {"n": 2})
    files.save_json(p, {"n": 3})
    assert files._read(bak) == {"n": 1}
    os.utime(bak, (1, 1))
    p.write_text("", "utf-8")
    files.save_json(p, {"n": 4})
    assert files._read(bak) == {"n": 1}
    os.utime(bak, (1, 1))
    files.save_json(p, {"n": 5})
    assert files._read(bak) == {"n": 4}


async def test_kitsu_down_uses_the_last_good_card() -> None:
    up = {"on": True, "n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        up["n"] += 1
        if not up["on"]:
            return httpx.Response(503)
        return httpx.Response(200, json={"data": {"id": "7", "attributes": {
            "canonicalTitle": "X", "titles": {"en_jp": "X"}, "episodeCount": 12,
            "subtype": "TV"}}})  # fmt: skip

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        await kitsu.get_anime(c, "7")
        up.update(on=False, n=0)
        kitsu._cache._data.clear() if hasattr(kitsu._cache, "_data") else None
        kitsu._offline = None  # como tras reiniciar: sale del disco
        got = await kitsu.get_anime(c, "7")
        assert got["attributes"]["episodeCount"] == 12 and up["n"] == 2  # con un reintento
        with pytest.raises(httpx.HTTPStatusError):
            await kitsu.get_anime(c, "8")

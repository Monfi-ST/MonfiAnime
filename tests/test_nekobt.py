"""nekoBT: resultados con idiomas del mediainfo y mezcla con Nyaa."""

import httpx

from app import config
from app.sources import nekobt

NEKO = {
    "error": False,
    "data": {
        "more": False,
        "results": [
            {
                "id": "1", "title": "[VARYG] Cyberpunk Edgerunners S02 1080p NF WEB-DL MULTi",
                "infohash": "A" * 40, "filesize": "5000", "seeders": "20", "leechers": "1",
                "audio_lang": "ja,en,es-419,es-es", "sub_lang": "en,es-es",
            },
            {"id": "2", "title": "borrado", "infohash": "b" * 40, "deleted": True},
        ],
    },
}  # fmt: skip


async def test_search_maps_languages(monkeypatch) -> None:
    monkeypatch.setattr(config, "NEKOBT", True)
    nekobt._cache._data.clear()
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.params["query"])
        return httpx.Response(200, json=NEKO)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        items = await nekobt.search(
            c, ["Cyberpunk: Edgerunners II", "Cyberpunk: Edgerunners II"], 1
        )
    assert seen == ["Cyberpunk Edgerunners", "Cyberpunk Edgerunners 01"]
    assert len(items) == 1
    it = items[0]
    assert it.infohash == "a" * 40 and it.source == "nekobt" and it.audio_es
    assert it.subs == ("en", "es-es") and it.size == 5000


async def test_search_survives_errors_and_rests(monkeypatch) -> None:
    monkeypatch.setattr(config, "NEKOBT", True)
    monkeypatch.setattr(nekobt, "paused_until", 0.0)
    nekobt._cache._data.clear()
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        assert await nekobt.search(c, ["Show"], 3) == []
        n = len(calls)
        assert await nekobt.search(c, ["Show"], 3) == []
    assert len(calls) == n

import tempfile
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app import config, main, notice
from app.meta import kitsu
from app.sources import nyaa

XML = (Path(__file__).parent / "fixtures" / "nyaa_frieren_s2_05.xml").read_text("utf-8")
KITSU = {
    "data": {
        "attributes": {
            "canonicalTitle": "Sousou no Frieren 2nd Season",
            "titles": {"en_jp": "Sousou no Frieren 2nd Season", "en": "Frieren Season 2"},
            "episodeCount": 10,
            "subtype": "TV",
        }
    }
}


def _handler(req: httpx.Request) -> httpx.Response:
    if req.url.host in ("kitsu.io", "kitsu.app"):
        if "filter[text]" in req.url.params:  # búsqueda de la franquicia
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json=KITSU)
    if req.url.host == "nyaa.si":
        return httpx.Response(200, text=XML)
    return httpx.Response(404)


def _client(monkeypatch, rd_handler=None, token: str = "") -> TestClient:
    """App con Kitsu/Nyaa simulados. Aislada del .env real: sin token y sqlite en memoria,
    salvo que se pase `token` (y `rd_handler` para simular Real-Debrid)."""
    real = httpx.AsyncClient

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.real-debrid.com" and rd_handler:
            return rd_handler(req)
        return _handler(req)

    def fake_client(*a, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real(*a, **kw)

    monkeypatch.setattr(main.httpx, "AsyncClient", fake_client)
    monkeypatch.setattr(config, "RD_TOKEN", token)
    monkeypatch.setattr(config, "DEEPL_API_KEY", "")
    monkeypatch.setattr(config, "TORBOX_API_KEY", "")
    monkeypatch.setattr(config, "HIDE_UNPLAYABLE", False)
    # Vídeos de aviso: carpeta temporal y "vídeo" = el título en texto (ffmpeg real: test_notice).
    monkeypatch.setattr(config, "NOTICE_DIR", Path(tempfile.mkdtemp()))
    monkeypatch.setattr(
        notice, "render", lambda n, out: out.write_text(f"{n.title}|{n.detail}", encoding="utf-8")
    )
    monkeypatch.setattr(config, "PROBE_DB", ":memory:")
    monkeypatch.setattr(config, "RD_REQUESTS_PER_SEC", 10**6)
    monkeypatch.setattr(config, "RD_ADDMAGNET_PER_MIN", 10**6)
    kitsu._cache._data.clear()
    nyaa._cache._data.clear()
    main._resolved._data.clear()
    return TestClient(main.app)


def assert_notice(c: TestClient, r, title: str) -> str:
    """/resolve redirige al vídeo de aviso y este se sirve; devuelve su "contenido"."""
    assert r.status_code == 302
    loc = r.headers["location"]
    assert loc.startswith(f"{config.BASE_URL}/notice/") and loc.endswith(".mp4")
    v = c.get(loc.removeprefix(config.BASE_URL))
    assert v.status_code == 200 and v.headers["content-type"] == "video/mp4"
    assert v.text.startswith(title)
    return v.text


def test_manifest(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        m = c.get("/manifest.json")
    assert m.status_code == 200
    body = m.json()
    assert body["resources"] == ["stream", "subtitles"]
    assert body["idPrefixes"] == ["kitsu", "tt"]


def test_cors(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        r = c.get("/manifest.json", headers={"Origin": "https://web.stremio.com"})
    assert r.headers["access-control-allow-origin"] == "*"


def test_stream_kitsu(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        r = c.get("/stream/series/kitsu:49240:5.json")
    streams = r.json()["streams"]
    assert streams, "debería haber streams"
    for s in streams:
        assert s["url"].startswith(f"{config.BASE_URL}/resolve/")
        assert "ep=5&s=2" in s["url"]
        assert s["behaviorHints"]["bingeGroup"].startswith("monfianime|")
    assert all(" - 05 " in s["title"] for s in streams)
    # Dentro de lo que RD suele bloquear (WEB-DL), Erai-raws (MultiSub) va antes que lo demás
    blocked = [s["name"] for s in streams if "❔" in s["name"]]
    assert "🌐" in blocked[0] and "❔" not in streams[0]["name"]


def test_stream_imdb_empty(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        assert c.get("/stream/series/tt1234567:1:5.json").json() == {"streams": []}


def test_parse_stremio_id() -> None:
    assert main.parse_stremio_id("kitsu:46474:5") == ("46474", 5)
    assert main.parse_stremio_id("kitsu:46474") == ("46474", None)
    assert main.parse_stremio_id("tt0388629:1:5") is None


def test_resolve_without_token(monkeypatch) -> None:
    monkeypatch.setattr(config, "RD_TOKEN", "")
    with _client(monkeypatch) as c:
        r = c.get("/resolve/" + "a" * 40 + "?ep=5&s=2", follow_redirects=False)
        assert_notice(c, r, "Falta el token de Real-Debrid")

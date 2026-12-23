"""iPad por la red de casa: qué se puede pedir, emparejamiento y enlaces para VLC."""

from urllib.parse import unquote

from app import config, remote
from tests.test_main import _client

R = "http://192.168.1.10:7001"
POST = {"x-monfi-remote": "1"}


def _remote(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "REMOTE", True)
    monkeypatch.setattr(remote, "client_ok", lambda request: True)
    monkeypatch.setattr(remote, "devices", remote.Devices(tmp_path / "devices.json"))
    remote._pair.update(code="", until=0.0, tries=0)
    return _client(monkeypatch)


def test_unpaired_device_gets_pairing_page_and_nothing_else(monkeypatch, tmp_path) -> None:
    from app import webapp

    with _remote(monkeypatch, tmp_path) as c:
        r = c.get(R + "/")
        assert r.status_code == 200 and "Conectar" in r.text and webapp.TOKEN not in r.text
        assert c.get(R + "/api/history").status_code == 401
        assert c.get(R + "/manifest.json").status_code == 404  # nada de Stremio
        assert c.get(R + "/app/icon-180.png").status_code == 200
        # DNS rebinding: el Host tiene que ser una IP.
        assert c.get(R + "/", headers={"host": "evil.example:7001"}).status_code == 403


def test_pairing_with_code(monkeypatch, tmp_path) -> None:
    from app import webapp

    with _remote(monkeypatch, tmp_path) as c:
        code = remote.pair_code()["code"]
        bad = "000000" if code != "000000" else "111111"
        assert "error" in c.post(R + "/api/remote/pair", json={"code": bad}, headers=POST).json()
        assert (
            c.post(R + "/api/remote/pair", json={"code": code}).status_code == 403
        )  # sin cabecera
        r = c.post(R + "/api/remote/pair", json={"code": code}, headers=POST)
        assert r.json() == {"ok": True} and remote.COOKIE in r.cookies
        page = c.get(R + "/")
        assert (
            'content="1"' in page.text and webapp.TOKEN not in page.text
        )  # la app, sin el token del PC
        assert c.get(R + "/api/history").status_code == 200
        # Lo del PC sigue cerrado aunque esté emparejado.
        for path in (
            "/api/play",
            "/api/restart",
            "/api/setup/save",
            "/api/ai/open",
            "/api/remote/forget",
        ):
            assert c.post(R + path, json={}, headers=POST).status_code == 403, path
        assert c.get(R + "/api/remote/info").status_code == 403


def test_code_tries_are_limited(monkeypatch, tmp_path) -> None:
    with _remote(monkeypatch, tmp_path):
        code = remote.pair_code()["code"]
        for _ in range(remote.CODE_TRIES):
            assert not remote.check_code("x")
        assert not remote.check_code(code)  # agotado: hay que pedir otro


def test_local_port_is_untouched(monkeypatch, tmp_path) -> None:
    from app import webapp

    with _remote(monkeypatch, tmp_path) as c:
        r = c.get("/", headers={"host": "127.0.0.1:7000"})
        assert webapp.TOKEN in r.text and 'content="1"' not in r.text
        assert c.get("/manifest.json").status_code == 200


def test_vlc_links(monkeypatch, tmp_path) -> None:
    sub = tmp_path / "es.srt"
    sub.write_text("1\n00:00:01,000 --> 00:00:02,000\nHola\n", "utf-8")
    with _remote(monkeypatch, tmp_path) as c:
        v, s = (
            remote.cap("video", "https://cdn.example/x.mkv?token=secreto"),
            remote.cap("sub", str(sub)),
        )
        url = remote.vlc_url("192.168.1.10:7001", v, s)
        assert url.startswith("vlc-x-callback://x-callback-url/stream?url=")
        assert "secreto" not in unquote(url)  # la clave del debrid no va a VLC
        r = c.get(R + f"/rv/{v}", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"].endswith("token=secreto")
        assert c.get(R + f"/rs/{s}.srt").text.startswith("1\n")
        assert c.get(R + f"/rs/{v}.srt").status_code == 404  # cada token vale para lo suyo
        assert c.get(R + "/rv/nope", follow_redirects=False).status_code == 404


def test_rplay_prepares_vlc_link(monkeypatch, tmp_path) -> None:
    import time

    from app import webapp
    from app.sources.nyaa import NyaaItem

    async def fake_pick(app_, st, kitsu_id, ep, chosen, alive=None):
        st.title = "Frieren · Episodio 3"
        it = NyaaItem(title="[SubsPlease] Frieren - 03 (1080p).mkv", infohash="a" * 40, size=1,
                      seeders=1, leechers=0, category="1_2", url="", trusted=False)  # fmt: skip
        return webapp.Picked(None, "Frieren", ep, it, "https://cdn.example/v.mkv", None)

    monkeypatch.setattr(webapp, "pick_and_resolve", fake_pick)
    with _remote(monkeypatch, tmp_path) as c:
        code = remote.pair_code()["code"]
        c.post(R + "/api/remote/pair", json={"code": code}, headers=POST)
        r = c.post(R + "/api/rplay", json={"kitsu_id": "46474", "ep": 3}, headers=POST).json()
        assert r["ok"]
        for _ in range(50):
            s = c.get(R + "/api/rstatus").json()
            if s["stage"] == "ready":
                break
            time.sleep(0.05)
        assert s["stage"] == "ready" and s["open"].startswith("vlc-x-callback://")
        token = unquote(s["open"]).split("/rv/")[1].split("&")[0]
        assert (
            c.get(R + f"/rv/{token}", follow_redirects=False).headers["location"].endswith("v.mkv")
        )


def test_other_ips_keeps_hotspot_and_skips_virtual(monkeypatch) -> None:
    ips = ["192.168.1.5", "192.168.137.1", "172.28.0.1", "172.20.10.3", "192.168.56.1", "8.8.8.8"]
    monkeypatch.setattr(remote.socket, "getaddrinfo",
                        lambda *a: [(0, 0, 0, "", (ip, 0)) for ip in ips])  # fmt: skip
    assert remote.other_ips("192.168.1.5") == ["192.168.137.1", "172.20.10.3"]


def test_firewall_rule_is_narrow() -> None:
    args = remote.firewall_args()
    assert "remoteip=localsubnet" in args and "protocol=TCP" in args
    assert f"localport={remote.config.REMOTE_PORT}" in args

"""El informe de "Algo falla" ayuda sin contar nada tuyo."""

from __future__ import annotations

import httpx

from app import config, report, webapp

from .test_main import _client

HDR = {"host": "127.0.0.1:7000", "x-monfi-token": webapp.TOKEN}
LOG = """2026-12-23 20:00:00,000 INFO httpx: HTTP Request: GET https://api.x.com/a "HTTP/1.1 200 OK"
2026-12-23 20:00:01,000 ERROR monfianime: Error no controlado en /api/play
Traceback (most recent call last):
  File "C:\\Users\\Pepito Perez\\MonfiAnime\\app\\main.py", line 1, in x
ValueError: https://cdn.torbox.app/dld/abcdefghijklmnop1234?token=SECRETO-LARGO pepe@example.com
2026-12-23 20:00:02,000 INFO monfianime: abre 192.168.1.44 con mi-clave-de-rd
"""


def test_nothing_personal_leaves(monkeypatch) -> None:
    monkeypatch.setenv("RD_TOKEN", "mi-clave-de-rd")
    out = report.clean(LOG)
    for bad in ("mi-clave-de-rd", "SECRETO", "Pepito", "pepe@", "192.168", "abcdefghijk"):
        assert bad not in out, bad
    assert "cdn.torbox.app" in out and "main.py" in out  # lo útil se queda


def test_problems_come_with_their_detail() -> None:
    bad, last = report.pick_lines(LOG.splitlines())
    assert "Traceback" in bad[1] and "ValueError" in bad[-1] and len(bad) == 4
    assert not any("HTTP Request" in x for x in last)


def test_api_says_what_is_wrong(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)

    def rd(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"type": "free", "expiration": "2026-01-01T0"})

    with _client(monkeypatch, rd, "x" * 20) as c:
        assert c.post("/api/report").status_code == 403  # sin el token de la app
        r = c.post("/api/report", headers=HDR, json={}).json()
        rows = {x["id"]: x for x in r["checks"]}
        assert rows["rd"]["ok"] is False and "premium" in rows["rd"]["text"]
        assert "COMPROBACIONES" in r["report"] and "x" * 20 not in r["report"]
        assert c.post("/api/report/client", headers=HDR, json={"error": "boom"}).json()["ok"]

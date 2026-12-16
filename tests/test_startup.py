import logging
import socket

from app import __main__ as entry
from app import config
from tests.test_main import _client


def test_health(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        r = c.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert isinstance(body["uptime_s"], int)
    assert isinstance(body["rd_token"], bool)


def test_port_busy_exits_with_clear_log(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        monkeypatch.setattr(config, "PORT", port)
        monkeypatch.setattr(entry, "port_owner", lambda p: "PID 42 (python.exe)")
        ran = []
        monkeypatch.setattr(entry.uvicorn, "run", lambda *a, **k: ran.append(1))
        try:
            code = entry.main()
        finally:
            for h in logging.getLogger().handlers:
                h.close()
            logging.getLogger().handlers.clear()
    assert code == entry.EXIT_PORT_BUSY
    assert not ran
    text = (tmp_path / "addon.log").read_text("utf-8")
    assert f"Puerto {port} ocupado por PID 42 (python.exe)" in text


def test_port_free() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert entry.port_is_free("127.0.0.1", port)

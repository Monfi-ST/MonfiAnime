from pathlib import Path

import pytest

from app import config, foryou, sync
from app.ai import AIManager
from app.meta import kitsu
from app.sources import nyaa
from app.subs import animetosho, mkvsubs, tools


@pytest.fixture(autouse=True)
def _no_real_ffprobe(monkeypatch) -> None:
    """Las URLs de los tests son falsas: sin esto, ffprobe intentaría conectarse. Los tests
    que necesitan pistas sustituyen `probe_streams` con las suyas."""
    monkeypatch.setattr(tools, "probe_streams", lambda url: [])


@pytest.fixture(autouse=True)
def _no_real_ranges(monkeypatch, request) -> None:
    """Lo mismo con la lectura por el índice del MKV (tiene sus propios tests)."""
    if "mkvsubs" in request.node.nodeid:
        return

    def no(url, outs, client=None, on_part=None):  # noqa: ANN001, ARG001
        raise mkvsubs.NoIndex("tests")

    monkeypatch.setattr(mkvsubs, "extract", no)


@pytest.fixture(autouse=True)
def _fresh_nyaa(monkeypatch) -> None:
    """Sin espaciado entre peticiones ni restos (caché, pausas) de otros tests."""
    monkeypatch.setattr(config, "NYAA_MIN_INTERVAL", 0.0)
    nyaa.reset()
    monkeypatch.setattr(animetosho, "_down_until", 0.0)


@pytest.fixture(autouse=True)
def _no_real_ai(monkeypatch) -> None:
    """Los tests no tocan la IA real (ni su PID en data/ ni el Ollama que esté encendido)."""
    monkeypatch.setattr(AIManager, "kill_orphan", lambda self: None)
    monkeypatch.setattr("app.setup.AI_PENDING", Path("no-existe") / "ai.json")
    monkeypatch.setattr("app.setup.INSTALL_PENDING", Path("no-existe") / "setup.json")


@pytest.fixture(autouse=True)
def _no_nekobt(monkeypatch) -> None:
    """nekoBT apagado salvo en sus propios tests (que lo activan con un transporte falso)."""
    monkeypatch.setattr(config, "NEKOBT", False)
    monkeypatch.setattr(config, "TORRENTIO", False)


@pytest.fixture(autouse=True)
def _no_real_sync(monkeypatch, tmp_path) -> None:
    """Los tests no tocan la carpeta de la nube que haya configurada en este PC."""
    monkeypatch.setattr(sync, "CONFIG_PATH", tmp_path / "sync.json")


@pytest.fixture(autouse=True)
def _no_real_foryou(monkeypatch, tmp_path) -> None:
    """Ni lo guardado de "Para ti" en este PC."""
    st = foryou.Store(tmp_path / "foryou")
    monkeypatch.setattr(foryou, "store", lambda _app: st)


@pytest.fixture(autouse=True)
def _no_saved_kitsu(monkeypatch, tmp_path) -> None:
    """Sin fichas guardadas de otro test, ni esperas al reintentar."""
    monkeypatch.setattr(kitsu, "OFFLINE_PATH", tmp_path / "kitsu.json")
    monkeypatch.setattr(kitsu, "_offline", None)
    monkeypatch.setattr(kitsu, "RETRY_S", 0)

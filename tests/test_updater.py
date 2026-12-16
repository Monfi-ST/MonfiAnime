"""Actualizador: instala el zip de GitHub sin tocar lo del usuario y deshace si falla."""

import io
import json
import zipfile

import httpx
import pytest

from app import updater


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for rel, text in files.items():
            z.writestr(f"Monfi-ST-MonfiAnime-abc1234/{rel}", text)
    return buf.getvalue()


@pytest.fixture
def root(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("v1")
    (tmp_path / "app" / "old.py").write_text("old")
    (tmp_path / "pyproject.toml").write_text("deps=1")
    (tmp_path / ".env").write_text("RD_TOKEN=secreto")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "history.json").write_text("{}")
    (tmp_path / "data" / "update").mkdir()
    (tmp_path / "data" / "update" / "manifest.json").write_text(
        json.dumps(["app/main.py", "app/old.py", "pyproject.toml"])
    )
    return tmp_path


def test_apply_updates_program_and_keeps_user_files(root) -> None:
    data = _zip({
        "app/main.py": "v2", "app/new.py": "n", "pyproject.toml": "deps=2",
        ".env": "RD_TOKEN=del_repo", "data/history.json": "[]", "tools/x": "x",
    })  # fmt: skip
    res = updater.apply_zip(data, "f" * 40, root)
    assert (root / "app" / "main.py").read_text() == "v2"
    assert (root / "app" / "new.py").exists() and not (root / "app" / "old.py").exists()
    assert (root / ".env").read_text() == "RD_TOKEN=secreto"
    assert (root / "data" / "history.json").read_text() == "{}"
    assert not (root / "tools").exists()
    assert res["deps_changed"] is True
    assert updater.installed(root)["sha"] == "f" * 40


def test_apply_rolls_back_on_error(root, monkeypatch) -> None:
    real = updater.Path.write_bytes
    calls = {"n": 0}

    def flaky(self, content):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disco lleno")
        return real(self, content)

    monkeypatch.setattr(updater.Path, "write_bytes", flaky)
    with pytest.raises(OSError):
        updater.apply_zip(_zip({"app/main.py": "v2", "app/zz.py": "z"}), "f" * 40, root)
    assert (root / "app" / "main.py").read_text() == "v1"
    assert not (root / "app" / "zz.py").exists()
    assert updater.installed(root) == {}


def test_apply_rejects_foreign_zip(root) -> None:
    with pytest.raises(RuntimeError):
        updater.apply_zip(_zip({"README.md": "otra cosa"}), "f" * 40, root)


async def test_check_lists_new_commits(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(updater, "is_dev", lambda root=None: False)
    monkeypatch.setattr(updater, "installed", lambda root=None: {"sha": "a" * 40})
    updater._checked.clear()

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/commits/main"):
            return httpx.Response(200, json={"sha": "b" * 40})
        assert "/compare/" in req.url.path
        c = [
            {
                "sha": s * 40,
                "commit": {
                    "message": f"cambio {s}\n\ncuerpo",
                    "author": {"date": "2026-12-15T10:00:00Z"},
                },
            }
            for s in "cd"
        ]  # noqa: E501
        return httpx.Response(200, json={"commits": c})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        res = await updater.check(c, force=True)
    assert res["available"] and res["latest"] == "b" * 40
    assert [x["msg"] for x in res["commits"]] == ["cambio d", "cambio c"]


async def test_check_private_repo_without_token(monkeypatch) -> None:
    monkeypatch.setattr(updater, "is_dev", lambda root=None: False)
    updater._checked.clear()
    transport = httpx.MockTransport(lambda req: httpx.Response(404, json={}))
    async with httpx.AsyncClient(transport=transport) as c:
        res = await updater.check(c, force=True)
    assert res["error"] == "token" and not res["available"]


def test_entries_expands_public_commit_bodies() -> None:
    msg = "Novedades del 16/12/2026\n\n- Audio en español\n- nekoBT\n"
    assert updater._entries(msg) == ["Audio en español", "nekoBT"]
    assert updater._entries("cambio c\n\ncuerpo") == ["cambio c"]

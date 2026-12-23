"""Tu perfil ("Seguir viendo" y pendientes) en varios PCs, por tu Google Drive.

Sin instalar nada ni servidor propio: se conecta por la API con el permiso `drive.appdata`, que
solo deja ver la carpeta oculta de esta app (no el resto del Drive). Cada PC escribe SOLO su
fichero (`perfil-<id>.json`) y lee los de los demás, así que nunca hay conflictos. Se juntan
episodio a episodio: gana lo más reciente y lo visto, visto queda; lo que se quita deja una marca
con su hora para que no vuelva desde otro PC. Nunca se suben claves.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import platform
import secrets
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from app import config
from app.watch import eps_of
from app.watchlist import watchlist

log = logging.getLogger("monfianime.sync")
router = APIRouter()
CONFIG_PATH = config.DATA_DIR / "sync.json"
EVERY_S = 60
MAX_BYTES = 5_000_000
LOGIN_S = 600
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
FILES = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
ABOUT = "https://www.googleapis.com/drive/v3/about"
SCOPE = "https://www.googleapis.com/auth/drive.appdata"
REDIRECT = f"http://127.0.0.1:{config.PORT}/api/sync/callback"


# --- mezcla (funciones puras) -----------------------------------------------------------------


def _ts(x) -> float:  # noqa: ANN001
    v = x.get("ts", 0) if isinstance(x, dict) else x
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else 0.0


def merge_gone(a: dict, b: dict) -> dict:
    return {k: max(_ts(a.get(k, 0)), _ts(b.get(k, 0))) for k in {*a, *b}}


def merge_entry(a: dict, b: dict, gone: float = 0.0) -> dict:
    """Un anime que está en los dos sitios (o en uno, con b = {})."""
    old, new = sorted((a, b), key=lambda e: (_ts(e), json.dumps(e, sort_keys=True)))
    off = {int(k): v for k, v in merge_gone(a.get("off") or {}, b.get("off") or {}).items()}
    ea, eb = eps_of(a), eps_of(b)
    eps = {}
    for n in sorted({*ea, *eb}):
        cut = max(off.get(n, 0.0), gone)
        ok = [v for v in (ea.get(n), eb.get(n)) if v and (_ts(v) > cut or not cut)]
        if not ok:
            continue
        best = max(ok, key=lambda v: (_ts(v), v.get("pos", 0), v.get("dur", 0)))
        # Visto en un sitio y abierto después en otro sigue visto; con su propia hora, para que
        # una marca de "no visto" posterior que llegue más tarde lo quite igual.
        seen = max((_ts(v.get("seen", _ts(v))) for v in ok if v.get("done")), default=0.0)
        out_v = {k: x for k, x in best.items() if k != "seen"}
        out_v["done"] = any(v.get("done") for v in ok) and (seen > cut or not cut)
        if out_v["done"] and seen < _ts(best):
            out_v["seen"] = seen
        eps[n] = out_v
    out = {**old, **new, "eps": {str(n): v for n, v in eps.items()}}
    # La marca se queda aunque el episodio vuelva: un visto anterior a ella no cuenta.
    off = {str(n): t for n, t in sorted(off.items()) if t > gone}
    if off:
        out["off"] = off
    else:
        out.pop("off", None)
    return out


def merge_history(a: dict, b: dict, gone: dict) -> dict:
    out = {}
    for k in {*a, *b}:
        cut = _ts(gone.get(k, 0))
        if cut and max(_ts(a.get(k, {})), _ts(b.get(k, {}))) <= cut:
            continue
        out[k] = merge_entry(a.get(k, {}), b.get(k, {}), cut)
    return out


def merge_watchlist(a: dict, b: dict, gone: dict) -> dict:
    out = {}
    for k in {*a, *b}:
        both = [x for x in (a.get(k), b.get(k)) if x]
        old, new = both[0], both[-1]
        if len(both) == 2:
            old, new = sorted(both, key=lambda e: (_ts(e), json.dumps(e, sort_keys=True)))
        cut = _ts(gone.get(k, 0))
        if not cut or _ts(new) > cut:
            out[k] = {**old, **new}
    return out


def _clean(raw: object) -> dict | None:
    """Lo leído de la nube puede estar a medias o tocado: solo lo que tiene la forma buena."""
    if not isinstance(raw, dict) or raw.get("v") != 1:
        return None

    def table(name: str, kind) -> dict:  # noqa: ANN001
        t = raw.get(name)
        t = t if isinstance(t, dict) else {}
        return {k: v for k, v in t.items() if str(k).isdigit() and isinstance(v, kind)}

    def episode(v: dict) -> dict:
        nums = {x: _ts(v[x]) for x in ("pos", "dur", "ts", "seen") if x in v}
        return {"done": bool(v.get("done"))} | nums

    hist = {}
    for k, e in table("history", dict).items():
        eps, off = e.get("eps", {}), e.get("off", {})
        if not isinstance(eps, dict) or not isinstance(off, dict):
            continue
        good = {n: episode(v) for n, v in eps.items() if str(n).isdigit() and isinstance(v, dict)}
        e = e | {"id": k, "eps": good}
        e.pop("off", None)
        if off:
            e["off"] = {n: _ts(t) for n, t in off.items() if str(n).isdigit()}
        hist[k] = e
    return {
        "name": str(raw.get("name") or "Otro PC")[:40],
        "ts": _ts(raw),
        "history": hist,
        "watchlist": {k: v | {"id": k} for k, v in table("watchlist", dict).items()},
        "history_gone": table("history_gone", int | float),
        "watchlist_gone": table("watchlist_gone", int | float),
    }


# --- Google Drive -----------------------------------------------------------------------------


class SyncError(Exception):
    """Con un texto para enseñar en la app."""


class NeedLogin(SyncError):
    """Google ya no acepta la sesión: hay que volver a conectar."""


def google_client() -> dict | None:
    """El "cliente OAuth" de tipo escritorio con el que la app se presenta ante Google (en ese
    tipo el secreto no es confidencial). Va con la app; en desarrollo, el JSON tal cual en data/."""
    for p in (config.ROOT / "app" / "google-client.json",
              *sorted(config.DATA_DIR.glob("client_secret*.json"))):  # fmt: skip
        try:
            c = json.loads(p.read_text("utf-8"))["installed"]
            return {"client_id": c["client_id"], "client_secret": c["client_secret"]}
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


class Drive:
    """Lo justo de la API de Drive, en la carpeta oculta de la app."""

    def __init__(self, http: httpx.AsyncClient, refresh: str) -> None:
        self.http, self.refresh = http, refresh
        self._access, self._until = "", 0.0

    async def _token(self) -> str:
        if time.monotonic() >= self._until:
            data = {**(google_client() or {}), "refresh_token": self.refresh}
            r = await self.http.post(TOKEN_URL, data=data | {"grant_type": "refresh_token"})
            if r.status_code in (400, 401):
                log.warning("Drive: sesión rechazada (%s)", r.json().get("error"))
                raise NeedLogin("Google ha cerrado la sesión, vuelve a conectar")
            r.raise_for_status()
            j = r.json()
            self._access = j["access_token"]
            self._until = time.monotonic() + j.get("expires_in", 3600) - 120
        return self._access

    async def _call(self, method: str, url: str, **kw) -> httpx.Response:  # noqa: ANN003
        for last in (False, True):
            auth = {"authorization": f"Bearer {await self._token()}"}
            r = await self.http.request(
                method, url, headers=auth | kw.get("headers", {}),
                **{k: v for k, v in kw.items() if k != "headers"},
            )  # fmt: skip
            if r.status_code == 401 and not last:
                self._until = 0.0
                continue
            r.raise_for_status()
            return r
        raise AssertionError

    async def list(self) -> list[dict]:
        params = {"spaces": "appDataFolder", "pageSize": 100, "orderBy": "createdTime",
                  "fields": "files(id,name,size,modifiedTime)"}  # fmt: skip
        return (await self._call("GET", FILES, params=params)).json().get("files", [])

    async def read(self, file_id: str) -> object:
        return (await self._call("GET", f"{FILES}/{file_id}", params={"alt": "media"})).json()

    async def write(self, file_id: str | None, name: str, body: bytes) -> str:
        if not file_id:
            meta = {"name": name, "parents": ["appDataFolder"]}
            file_id = (await self._call("POST", FILES, json=meta)).json()["id"]
        await self._call("PATCH", f"{UPLOAD}/{file_id}", params={"uploadType": "media"},
                         content=body, headers={"content-type": "application/json"})  # fmt: skip
        return file_id

    async def email(self) -> str:
        r = await self._call("GET", ABOUT, params={"fields": "user(emailAddress)"})
        return str(r.json().get("user", {}).get("emailAddress", ""))


# --- sincronizador ----------------------------------------------------------------------------


class Sync:
    def __init__(self, app_, path: Path | None = None) -> None:  # noqa: ANN001
        self.app = app_
        self.path = path or CONFIG_PATH
        try:
            self.conf = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            self.conf = {}
        self.login: dict = {}
        self._lock = asyncio.Lock()
        self._reset()

    def _reset(self) -> None:
        self.error, self.last, self.bytes = "", 0.0, 0
        self.others: list[dict] = []
        self._written = ""
        self._seen: dict[str, tuple[str, dict | None]] = {}  # fichero → (modificado, contenido)
        refresh = self.conf.get("refresh")
        self.drive = Drive(self.app.state.http, refresh) if refresh else None

    def _save(self, **values: str) -> None:
        self.conf = {"id": self.conf.get("id") or secrets.token_hex(4)} | values
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.conf), "utf-8")
        tmp.replace(self.path)
        self._reset()

    # --- entrar con Google ---

    def login_url(self) -> str:
        client = google_client()
        if not client:
            raise SyncError("Esta versión todavía no trae la conexión con Google")
        verifier = secrets.token_urlsafe(48)
        self.login = {"state": secrets.token_urlsafe(24), "verifier": verifier,
                      "until": time.monotonic() + LOGIN_S}  # fmt: skip
        digest = hashlib.sha256(verifier.encode()).digest()
        return f"{AUTH}?" + urlencode({
            "client_id": client["client_id"], "redirect_uri": REDIRECT, "response_type": "code",
            "scope": SCOPE, "state": self.login["state"], "access_type": "offline",
            "prompt": "consent", "code_challenge_method": "S256",
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
        })  # fmt: skip

    async def finish_login(self, state: str, code: str) -> None:
        login = self.login
        if (
            not login
            or time.monotonic() > login["until"]
            or not secrets.compare_digest(state.encode(), login["state"].encode())
        ):
            raise SyncError("Este enlace ya no vale. Vuelve a pulsar Conectar en MonfiAnime")
        self.login = {}  # de un solo uso
        if not code:
            raise SyncError("No has dado permiso, así que no se ha conectado nada")
        r = await self.app.state.http.post(TOKEN_URL, data={
            **(google_client() or {}), "code": code, "code_verifier": login["verifier"],
            "redirect_uri": REDIRECT, "grant_type": "authorization_code",
        })  # fmt: skip
        j = r.json() if r.status_code == 200 else {}
        if SCOPE not in j.get("scope", SCOPE).split():
            raise SyncError("Falta marcar la casilla del permiso de Google Drive")
        if not j.get("refresh_token"):
            log.warning("Drive: no se pudo entrar (HTTP %s)", r.status_code)
            raise SyncError("Google no ha aceptado la conexión. Prueba otra vez")
        async with self._lock:
            self._save(refresh=j["refresh_token"])
            try:
                self._save(refresh=j["refresh_token"], email=await self.drive.email())
            except (httpx.HTTPError, SyncError, ValueError):
                pass  # solo es para enseñar qué cuenta es

    async def logout(self) -> None:
        # Sin revocar en Google: el permiso es de la cuenta y desconectaría también los otros PCs.
        async with self._lock:
            self._save()

    # --- sincronizar ---

    async def _read(self) -> tuple[str | None, list[dict]]:
        """(id de mi fichero, lo de los demás). Solo baja lo que ha cambiado."""
        mine, seen = None, {}
        for f in await self.drive.list():
            name = f.get("name", "")
            if name == f"perfil-{self.conf['id']}.json":
                mine = mine or f["id"]
            elif name.startswith("perfil-") and int(f.get("size", 0)) <= MAX_BYTES:
                old = self._seen.get(f["id"])
                if old and old[0] == f["modifiedTime"]:
                    seen[f["id"]] = old
                    continue
                try:
                    data = _clean(await self.drive.read(f["id"]))
                except ValueError:
                    data = None  # a medio escribir: cuando esté entero cambiará la fecha
                seen[f["id"]] = (f["modifiedTime"], data)
        self._seen = seen
        return mine, [d for _, d in seen.values() if d]

    def _merge(self, others: list[dict]) -> dict:
        """Junta lo de los demás con lo de aquí (sin ceder el turno: nadie escribe en medio)."""
        from app.webapp import state

        state(self.app)
        hist, wl = self.app.state.history, watchlist(self.app)
        h, w, hg, wg = hist.load(), wl.load(), hist.gone.load(), wl.gone.load()
        h0, w0, hg0, wg0 = (json.dumps(x, sort_keys=True) for x in (h, w, hg, wg))
        for o in others:
            hg, wg = merge_gone(hg, o["history_gone"]), merge_gone(wg, o["watchlist_gone"])
        for o in others:
            h = merge_history(h, o["history"], hg)
            w = merge_watchlist(w, o["watchlist"], wg)
        # Apuntado en un PC y empezado después en otro: ya no está pendiente.
        w = {k: x for k, x in w.items() if _ts(h.get(k, {})) <= _ts(x)}
        for new, old, write in (
            (h, h0, hist._write), (w, w0, wl._write),
            (hg, hg0, hist.gone.write), (wg, wg0, wl.gone.write),
        ):  # fmt: skip
            if json.dumps(new, sort_keys=True) != old:
                write(new)
        return {"history": h, "watchlist": w, "history_gone": hg, "watchlist_gone": wg}

    async def run(self) -> None:
        if not self.drive:
            return
        async with self._lock:
            if not self.drive:
                return
            try:
                file_id, others = await self._read()
                mine = self._merge(others)
                body = json.dumps(mine, ensure_ascii=False, sort_keys=True)
                if body != self._written or not file_id:
                    doc = {"v": 1, "name": platform.node() or "PC", "ts": time.time()} | mine
                    raw = json.dumps(doc, ensure_ascii=False).encode()
                    await self.drive.write(file_id, f"perfil-{self.conf['id']}.json", raw)
                    self._written, self.bytes = body, len(raw)
                self.others = [{"name": o["name"], "ts": o["ts"]} for o in others]
                if self.error:
                    log.info("Sincronizar: vuelve a funcionar")
                self.error, self.last = "", time.time()
            except (httpx.HTTPError, SyncError, OSError, ValueError, KeyError) as e:
                msg = str(e) if isinstance(e, SyncError) else "no se puede llegar a Google Drive"
                if msg != self.error:
                    log.warning("Sincronizar: %s (%s)", msg, type(e).__name__)
                self.error = msg

    async def loop(self) -> None:
        while True:
            try:
                await self.run()
            except Exception:
                log.exception("Sincronizar")
            await asyncio.sleep(EVERY_S)

    def info(self) -> dict:
        return {"on": bool(self.drive), "ready": google_client() is not None,
                "email": self.conf.get("email", ""), "error": self.error, "last": self.last,
                "others": self.others, "bytes": self.bytes}  # fmt: skip


@router.get("/api/sync")
async def api_sync(request: Request) -> dict:
    return request.app.state.sync.info()


@router.post("/api/sync")
async def api_sync_do(request: Request) -> JSONResponse:
    """{action: connect | disconnect | now}. connect abre Google en el navegador de siempre."""
    from app.webapp import _deny, _json, check_request

    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    s: Sync = request.app.state.sync
    action = (await _json(request)).get("action", "now")
    if action == "connect":
        try:
            url = s.login_url()
        except SyncError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        opened = await asyncio.to_thread(webbrowser.open, url)
        return JSONResponse({"url": url, "opened": opened})
    if action == "disconnect":
        await s.logout()
    else:
        await s.run()
    return JSONResponse(s.info())


PAGE = """<!doctype html><html lang="es"><meta charset="utf-8"><title>MonfiAnime</title>
<style>body{background:#0f0b16;color:#eee7fb;font:20px/1.5 system-ui;display:grid;
place-content:center;height:90vh;text-align:center;padding:0 24px}h1{color:#9b72e8;margin:0}</style>
<h1>%s</h1><p>%s</p>"""


@router.get("/api/sync/callback")
async def api_sync_callback(request: Request, state: str = "", code: str = "") -> HTMLResponse:
    """Google vuelve aquí tras dar permiso. Lo protege `state` (un solo uso) y PKCE."""
    from app.webapp import _ALLOWED_HOSTS

    if request.headers.get("host", "") not in _ALLOWED_HOSTS:
        return HTMLResponse("No permitido", status_code=403)
    s: Sync = request.app.state.sync
    try:
        await s.finish_login(state, code)
    except SyncError as e:
        return HTMLResponse(PAGE % ("No se ha conectado", f"{e}."), status_code=400)
    except (httpx.HTTPError, ValueError):
        return HTMLResponse(PAGE % ("No se ha conectado", "No se puede llegar a Google."), 502)
    await s.run()
    return HTMLResponse(PAGE % ("Conectado", "Ya puedes cerrar esta pestaña y volver."))

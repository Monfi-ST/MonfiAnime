import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
# `override`: el supervisor también carga el .env y el servidor hereda sus variables; sin él,
# una clave cambiada en el asistente no valía hasta reiniciar el PC. utf-8-sig: BOM de PowerShell.
load_dotenv(ROOT / ".env", encoding="utf-8-sig", override=True)

RD_TOKEN = os.getenv("RD_TOKEN", "").strip()
BASE_URL = os.getenv("BASE_URL", "http://127.0.0.1:7000").rstrip("/")
HOST = "127.0.0.1"
PORT = 7000
# iPad / otros dispositivos de casa: segundo puerto en la red local (app/remote.py).
REMOTE = os.getenv("REMOTE", "").strip().lower() in ("1", "true", "yes", "si", "sí")
REMOTE_PORT = int(os.getenv("REMOTE_PORT", "7001"))
USER_AGENT = "MonfiAnime/0.1 (personal use)"

LOG_DIR = ROOT / "logs"
DATA_DIR = ROOT / "data"

# Sondeo de Real-Debrid
# Sondeo adaptativo: por orden de ranking hasta tener N ⚡ o hacer PROBE_MAX sondeos nuevos.
PROBE_TARGET_CACHED = int(os.getenv("PROBE_TARGET_CACHED", "5"))
PROBE_MAX = int(os.getenv("PROBE_MAX", "40"))
# 1 = campañas de una en una por prioridad (la del episodio abierto, luego su prefetch).
PROBE_CONCURRENCY = int(os.getenv("PROBE_CONCURRENCY", "1"))
RD_REQUESTS_PER_MIN = int(os.getenv("RD_REQUESTS_PER_MIN", "240"))
# RD también corta ráfagas (error 34) aunque no se pase de 250/min.
RD_REQUESTS_PER_SEC = int(os.getenv("RD_REQUESTS_PER_SEC", "3"))
# addMagnet tiene un límite propio (también cuentan los rechazados): a 20/min RD devolvía
# 429 tras 11-16 intentos; como mucho aceptó 16 en 60 s.
RD_ADDMAGNET_PER_MIN = int(os.getenv("RD_ADDMAGNET_PER_MIN", "10"))
PROBE_DB = os.getenv("PROBE_DB", str(DATA_DIR / "probes.sqlite"))

# Nyaa: si el RSS llega al tope de 75, se completa con la búsqueda HTML paginada.
NYAA_MAX_PAGES = int(os.getenv("NYAA_MAX_PAGES", "10"))  # Nyaa no pasa de 1000 resultados (14)
# /stream espera la paginación como mucho esto; el resto sigue en segundo plano (y en caché).
NYAA_PAGINATION_BUDGET = float(os.getenv("NYAA_PAGINATION_BUDGET", "1.5"))
# Nyaa banea la IP (429 también en el navegador) ante ráfagas: espaciado mínimo entre
# peticiones y, ante un 429, pausa global en la que solo se sirve de caché.
NYAA_MIN_INTERVAL = float(os.getenv("NYAA_MIN_INTERVAL", "0.35"))
NYAA_PAUSE_S = float(os.getenv("NYAA_PAUSE_S", "300"))

# Subtítulos ES externos (OpenSubtitles) sincronizados con alass.
OPENSUBTITLES_API_KEY = os.getenv("OPENSUBTITLES_API_KEY", "").strip()
OPENSUBTITLES_USER = os.getenv("OPENSUBTITLES_USER", "").strip()
OPENSUBTITLES_PASS = os.getenv("OPENSUBTITLES_PASS", "").strip()
_ALASS_LOCAL = ROOT / "tools" / "alass.exe"
ALASS_PATH = os.getenv("ALASS_PATH", str(_ALASS_LOCAL) if _ALASS_LOCAL.exists() else "alass")
FFMPEG_PATH = os.getenv("FFMPEG_PATH", "ffmpeg")
FFPROBE_PATH = os.getenv("FFPROBE_PATH", "ffprobe")
SUBS_DIR = Path(os.getenv("SUBS_DIR", str(DATA_DIR / "subs")))
# /subtitles espera la búsqueda como mucho esto.
SUBS_SEARCH_WAIT = float(os.getenv("SUBS_SEARCH_WAIT", "6"))
# El .srt "sincronizado" espera a alass como mucho esto; si no, sirve el original.
SUBS_SYNC_WAIT = float(os.getenv("SUBS_SYNC_WAIT", "90"))
# La traducción con la IA local tarda más (1-3 min por episodio): Stremio espera hasta esto.
SUBS_TRANSLATE_WAIT = float(os.getenv("SUBS_TRANSLATE_WAIT", "300"))
# Extraer una pista desde RD lee el vídeo entero (~15 MB/s medidos).
SUBS_EXTRACT_TIMEOUT = float(os.getenv("SUBS_EXTRACT_TIMEOUT", "300"))

# Traducción EN→ES de la pista inglesa del vídeo cuando no hay sub ES humano.
TRANSLATOR = os.getenv("TRANSLATOR", "deepl").strip().lower()  # vacío = desactivado
DEEPL_API_KEY = os.getenv("DEEPL_API_KEY", "").strip()
TRANSLATE_WARN_PCT = float(os.getenv("TRANSLATE_WARN_PCT", "10"))  # aviso por debajo de este %

# Vídeos de aviso de /resolve (motivo por el que no se puede reproducir).
NOTICE_DIR = Path(os.getenv("NOTICE_DIR", str(DATA_DIR / "notices")))
_FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
NOTICE_FONT = os.getenv("NOTICE_FONT", str(_FONTS / "segoeui.ttf"))
NOTICE_FONT_BOLD = os.getenv("NOTICE_FONT_BOLD", str(_FONTS / "segoeuib.ttf"))
# Lista de streams: BLOCKED/DEAD al final con 🚫 y el motivo (true = ocultarlos).
HIDE_UNPLAYABLE = os.getenv("HIDE_UNPLAYABLE", "false").strip().lower() in ("1", "true", "yes")

# TorBox (segundo proveedor, opcional): sin clave, todo solo con Real-Debrid.
TORBOX_API_KEY = os.getenv("TORBOX_API_KEY", "").strip()

# IA local (Ollama portable en tools\ollama, sin autoarranque) para traducir EN→ES.
# Se enciende al abrir la app o al hacer falta una traducción y se apaga sola.
OLLAMA_DIR = Path(os.getenv("OLLAMA_DIR", str(ROOT / "tools" / "ollama")))
OLLAMA_EXE = Path(os.getenv("OLLAMA_EXE", str(OLLAMA_DIR / "ollama.exe")))
OLLAMA_HOST = os.getenv("OLLAMA_HOST_PORT", "127.0.0.1:11435")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "gemma4:12b")
# Lotes a la vez. Vacío = según la gráfica (3 con ≥14 GB de VRAM, 1 si menos: con 8 GB tres
# contextos a la vez no caben y Ollama pasa parte del modelo a la CPU, mucho más lento).
OLLAMA_PARALLEL = int(os.getenv("OLLAMA_PARALLEL", "0") or 0)
# Sin la app abierta, la IA se apaga tras estos minutos sin traducir nada.
AI_IDLE_MINUTES = float(os.getenv("AI_IDLE_MINUTES", "5"))
# Orden de traductores (el primero que funcione): local = IA en este PC.
TRANSLATORS = [
    t.strip().lower() for t in os.getenv("TRANSLATORS", "local,deepl").split(",") if t.strip()
]

# App de escritorio (ventana del navegador en modo app + tu MPV).


def _registry_mpv() -> list[str]:
    """mpv.exe de los programas instalados (instalador Inno de winget y similares)."""
    try:
        import winreg
    except ImportError:
        return []
    out = []
    keys = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            root = winreg.OpenKey(hive, keys)
        except OSError:
            continue
        for i in range(winreg.QueryInfoKey(root)[0]):
            try:
                sub = winreg.OpenKey(root, winreg.EnumKey(root, i))
                name = str(winreg.QueryValueEx(sub, "DisplayName")[0])
                if "mpv" not in name.lower():
                    continue
                loc = str(winreg.QueryValueEx(sub, "InstallLocation")[0])
                out.append(str(Path(loc.strip('"')) / "mpv.exe"))
            except OSError:
                continue
    return out


def _find_mpv() -> str:
    import shutil

    local = Path(os.environ.get("LOCALAPPDATA", ""))
    progs = [Path(os.environ.get(k, "")) for k in ("ProgramFiles", "ProgramFiles(x86)")]
    for cand in (
        str(ROOT / "tools" / "mpv" / "mpv.exe"),
        shutil.which("mpv"),
        str(local / "Microsoft" / "WinGet" / "Links" / "mpv.exe"),
        *_registry_mpv(),
        str(local / "Programs" / "mpv" / "mpv.exe"),
        *(str(p / d / "mpv.exe") for p in progs for d in ("mpv", "MPV Player")),
    ):
        if cand and Path(cand).exists():
            return cand
    return ""


MPV_PATH = os.getenv("MPV_PATH", "").strip() or _find_mpv()
# Perfil de MPV de MonfiAnime (MPV Anime Build + ajustes propios) para quien no trae el suyo.
MPV_CONFIG_DIR = Path(os.getenv("MPV_CONFIG_DIR", str(ROOT / "tools" / "mpv-config")))
ANIME_BUILD_ZIP = "https://codeload.github.com/Chinna95P/mpv-anime-build/zip/refs/tags/v1.9.5"
NEKOBT = os.getenv("NEKOBT", "1").strip() not in ("0", "false", "no")  # 2ª fuente de torrents
NEKOBT_WAIT = float(os.getenv("NEKOBT_WAIT", "4"))  # s como mucho al abrir un episodio
# 3ª fuente: la API pública de Torrentio (muchos trackers; ver app/sources/torrentio.py).
TORRENTIO = os.getenv("TORRENTIO", "1").strip() not in ("0", "false", "no")
TORRENTIO_URL = os.getenv("TORRENTIO_URL", "https://torrentio.strem.fun").rstrip("/")
MPV_PIPE = os.getenv("MPV_PIPE", r"\\.\pipe\monfianime-mpv")
APP_HISTORY = Path(os.getenv("APP_HISTORY", str(DATA_DIR / "history.json")))
APP_WATCHLIST = Path(os.getenv("APP_WATCHLIST", str(DATA_DIR / "watchlist.json")))

# Kitsu migra de kitsu.io a kitsu.app (el 20-12-2026 kitsu.io daba timeout)
KITSU_API = os.getenv("KITSU_API", "https://kitsu.app/api/edge").rstrip("/")

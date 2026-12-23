"""Los fallos, dichos para quien solo quiere ver un episodio (el detalle va al log)."""

from __future__ import annotations

import httpx

KITSU_DOWN = "La base de datos de animes (Kitsu) no contesta ahora mismo. Prueba en un minuto"
OOPS = "Algo ha fallado por dentro. Vuelve a probar; si sigue igual, pulsa «Algo falla»"
_WHO = {
    "kitsu": "La base de datos de animes (Kitsu)", "anilist": "AniList",
    "real-debrid": "Real-Debrid", "torbox": "TorBox", "nyaa": "Nyaa",
}  # fmt: skip


def who(e: httpx.HTTPError) -> str:
    try:
        host = e.request.url.host
    except RuntimeError:
        return "Un servicio"
    return next((v for k, v in _WHO.items() if k in host), "Un servicio")


def plain(e: Exception) -> str:
    if isinstance(e, httpx.TimeoutException):
        return f"{who(e)} tarda demasiado en contestar. Vuelve a probar"
    if isinstance(e, httpx.TransportError):
        return "No hay conexión a internet, o se ha cortado. Compruébala y vuelve a probar"
    if isinstance(e, httpx.HTTPStatusError):
        if e.response.status_code == 429:
            return f"{who(e)} pide ir más despacio. Espera un minuto"
        return f"{who(e)} está fallando ahora mismo. Prueba en un rato"
    if isinstance(e, PermissionError):
        return "Otro programa tiene cogido un fichero de MonfiAnime. Vuelve a probar"
    if isinstance(e, OSError) and e.errno == 28:
        return "No queda espacio en el disco"
    return OOPS

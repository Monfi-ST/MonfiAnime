"""Diagnóstico: recorre los pasos de Real-Debrid para un infohash e imprime las respuestas
en bruto (para ver en qué paso salta el error 35 u otros).

Uso:  .venv\\Scripts\\python scripts\\rd_debug.py <infohash> [--ep N] [--season S] [--keep]
Borra al final el torrent si lo añadió este script (salvo --keep).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config  # noqa: E402
from app.debrid.realdebrid import API, is_video, pick_file, selected_links  # noqa: E402


def show(step: str, r: httpx.Response) -> object:
    try:
        body: object = r.json()
    except ValueError:
        body = r.text[:500]
    text = json.dumps(body, ensure_ascii=False, indent=2) if body != "" else "(vacío)"
    if len(text) > 3000:
        text = text[:3000] + "\n… (recortado)"
    print(f"\n=== {step} → HTTP {r.status_code}\n{text}")
    return body


def poll(c: httpx.Client, tid: str, until: set[str], seconds: float) -> dict:
    deadline = time.monotonic() + seconds
    while True:
        info = c.get(f"/torrents/info/{tid}").json()
        if info.get("status") in until or time.monotonic() > deadline:
            return info
        time.sleep(1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("infohash")
    ap.add_argument("--ep", type=int)
    ap.add_argument("--season", type=int)
    ap.add_argument("--keep", action="store_true", help="no borrar el torrent añadido")
    args = ap.parse_args()
    if not config.RD_TOKEN:
        print("Falta RD_TOKEN en .env")
        return 1
    h = args.infohash.lower()
    headers = {"Authorization": f"Bearer {config.RD_TOKEN}"}
    with httpx.Client(base_url=API, headers=headers, timeout=20) as c:
        mine = [t for t in c.get("/torrents", params={"limit": 1000}).json() if t["hash"] == h]
        print(f"En tu cuenta: {json.dumps(mine, ensure_ascii=False, indent=2) if mine else 'no'}")

        r = c.post("/torrents/addMagnet", data={"magnet": f"magnet:?xt=urn:btih:{h}"})
        added = show("addMagnet", r)
        if r.status_code >= 400:
            return 0
        tid = added["id"]
        try:
            info = poll(
                c,
                tid,
                {"waiting_files_selection", "downloaded"}
                | {"magnet_error", "dead", "error", "virus"},
                15,
            )
            show("info (antes de seleccionar)", httpx.Response(200, json=info))
            if info.get("status") == "waiting_files_selection":
                ids = [str(f["id"]) for f in info["files"] if is_video(f["path"])]
                show(
                    "selectFiles",
                    c.post(f"/torrents/selectFiles/{tid}", data={"files": ",".join(ids) or "all"}),
                )
                info = poll(c, tid, {"downloaded", "magnet_error", "dead", "error", "virus"}, 10)
                show("info (tras seleccionar)", httpx.Response(200, json=info))
            if info.get("status") != "downloaded":
                print(
                    f"\nNo está descargado ({info.get('status')}): no se puede probar unrestrict."
                )
                return 0
            target = pick_file(info["files"], args.ep, args.season)
            pairs = selected_links(info)
            todo = [p for p in pairs if target and p[0]["id"] == target["id"]] or pairs[:3]
            for f, link in todo:
                show(
                    f"unrestrict/link · {f['path']}",
                    c.post("/unrestrict/link", data={"link": link}),
                )
        finally:
            if not args.keep:
                show("delete", c.delete(f"/torrents/delete/{tid}"))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # la consola de Windows (cp1252) no tiene "→"
    sys.exit(main())

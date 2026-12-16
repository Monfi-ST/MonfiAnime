"""Backend DeepL (API v2). Medido en vivo: las marcas XML no se cobran; las entidades sí
cuentan como texto bruto (`&amp;` = 5), así que solo se escapa lo imprescindible. El
`context` no se cobra, pero con `tag_handling=xml` también se parsea como XML."""

from __future__ import annotations

import asyncio
import logging
from xml.sax.saxutils import escape

import httpx

from app.subs.translate import QuotaExceeded, TranslateError, Usage

log = logging.getLogger(__name__)

MAX_TEXTS = 50
MAX_BYTES = 120 * 1024  # DeepL: <128 KiB por petición


def batches(lines: list[str]) -> list[list[str]]:
    out: list[list[str]] = []
    cur: list[str] = []
    size = 0
    for line in lines:
        n = len(line.encode()) + 16
        if cur and (len(cur) >= MAX_TEXTS or size + n > MAX_BYTES):
            out.append(cur)
            cur, size = [], 0
        cur.append(line)
        size += n
    if cur:
        out.append(cur)
    return out


class DeepL:
    name = "deepl"

    def __init__(self, client: httpx.AsyncClient, key: str) -> None:
        self.client = client
        self.key = key
        host = "api-free.deepl.com" if key.endswith(":fx") else "api.deepl.com"
        self.base = f"https://{host}/v2"

    async def _request(self, method: str, path: str, **kw) -> dict:
        headers = {"Authorization": f"DeepL-Auth-Key {self.key}"}
        for delay in (2, 5, 10, None):
            r = await self.client.request(method, self.base + path, headers=headers, **kw)
            if r.status_code == 456:
                raise QuotaExceeded("DeepL: crédito agotado")
            if r.status_code in (429, 500, 503, 529) and delay is not None:
                log.info("DeepL %s: HTTP %d; reintento en %d s", path, r.status_code, delay)
                await asyncio.sleep(delay)
                continue
            if r.status_code != 200:
                raise TranslateError(f"DeepL {path}: HTTP {r.status_code}: {r.text[:200]}")
            return r.json()
        raise AssertionError("unreachable")

    async def translate(self, lines: list[str], context: str) -> list[str]:
        out: list[str] = []
        for batch in batches(lines):
            data = await self._request(
                "POST",
                "/translate",
                json={
                    "text": batch,
                    "source_lang": "EN",
                    "target_lang": "ES",
                    "tag_handling": "xml",
                    "split_sentences": "0",
                    "formality": "prefer_less",
                    "context": escape(context),
                },
                timeout=60,
            )
            got = [t["text"] for t in data.get("translations", [])]
            if len(got) != len(batch):
                raise TranslateError(f"DeepL devolvió {len(got)} líneas de {len(batch)}")
            out += got
        return out

    async def usage(self) -> Usage | None:
        data = await self._request("GET", "/usage")
        return Usage(int(data["character_count"]), int(data["character_limit"]))

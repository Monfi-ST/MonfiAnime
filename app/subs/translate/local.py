"""Traducción con la IA local (Ollama): EN→ES de España, por lotes en paralelo.

A la IA se le mandan las líneas en texto plano con las marcas de formato como ⟨N⟩ y se le
exige un JSON con exactamente el mismo número de líneas (salida estructurada de Ollama). Si
un lote vuelve con otro número de líneas se reintenta y, si no, se parte en dos; una línea
que no hay manera de traducir se queda en inglés (no se pierde el resto del episodio).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Callable
from xml.sax.saxutils import escape, unescape

import httpx

from app.ai import AIManager
from app.subs.translate import TranslateError, Usage

log = logging.getLogger(__name__)

BATCH = 20
CONTEXT_LINES = 4  # líneas anteriores que se dan como contexto (no se traducen)
_MARK = re.compile(r'<x id="(\d+)"\s*/>')
_PLAIN_MARK = re.compile(r"⟨(\d+)⟩")
_ENT = {"&apos;": "'", "&quot;": '"'}

SYSTEM = (
    "You are a professional anime fansub translator. Translate each English subtitle line "
    "into natural, colloquial Spanish from Spain (castellano): use tú/vosotros, keep it as "
    "short and punchy as real subtitles, and keep the tone of each character. Keep character "
    "names, honorifics (-san, -kun, -chan, -senpai, -sama, -dono), and attack or technique "
    "names exactly as in the original. Tokens like ⟨0⟩ or ⟨1⟩ are formatting markers: copy "
    "every marker exactly once, in the matching position. Never merge, split, skip or "
    'reorder lines. Answer only with JSON: {"lines": [...]} containing exactly as many '
    "strings as the input lines, in the same order."
)


def to_plain(xml: str) -> str:
    return unescape(_MARK.sub(lambda m: f"⟨{m.group(1)}⟩", xml), _ENT)


def from_plain(text: str) -> str:
    return _PLAIN_MARK.sub(lambda m: f'<x id="{m.group(1)}"/>', escape(text))


def _schema(n: int) -> dict:
    return {
        "type": "object",
        "properties": {
            "lines": {"type": "array", "items": {"type": "string"}, "minItems": n, "maxItems": n}
        },
        "required": ["lines"],
    }


ASK_TIMEOUT = 120.0
MAX_BAD = 10  # con esto, el modelo no sirve: se pasa al siguiente traductor


class LocalLLM:
    name = "local"

    def __init__(
        self,
        client: httpx.AsyncClient,
        ai: AIManager,
        batch: int = BATCH,
        parallel: int = 3,
    ) -> None:
        self.client = client
        self.ai = ai
        self.batch = batch
        self.parallel = parallel
        self._bad = 0  # respuestas inservibles seguidas
        self.on_progress: Callable[[int, int], None] | None = None
        self.on_part: Callable[[list[str], list[str]], None] | None = None  # (originales, ES)

    async def usage(self) -> Usage | None:
        return None  # sin límite

    async def warm(self) -> None:
        if self.ai.available:
            await self.ai.warm(self.client)

    async def translate(self, lines: list[str], context: str) -> list[str]:
        if not self.ai.available:
            raise TranslateError("IA local no instalada")
        try:
            await self.ai.ensure(self.client)
        except RuntimeError as e:
            raise TranslateError(str(e)) from e
        self.ai.busy += 1
        self._bad, t0 = 0, time.monotonic()
        try:
            chunks = [lines[i : i + self.batch] for i in range(0, len(lines), self.batch)]
            done = 0
            sem = asyncio.Semaphore(self.ai.parallel if self.parallel <= 0 else self.parallel)

            async def run(i: int, chunk: list[str]) -> list[str]:
                nonlocal done
                start = i * self.batch
                prev = [to_plain(x) for x in lines[max(0, start - CONTEXT_LINES) : start]]
                async with sem:
                    out = await self._batch(chunk, context, prev)
                if not done:
                    log.info("IA local: primer lote en %.0f s", time.monotonic() - t0)
                done += len(chunk)
                if self.on_part:
                    self.on_part(chunk, out)
                if self.on_progress:
                    self.on_progress(done, len(lines))
                return out

            tasks = [asyncio.create_task(run(i, c)) for i, c in enumerate(chunks)]
            try:
                results = await asyncio.gather(*tasks)
            finally:
                for t in tasks:
                    t.cancel()  # si uno falla, los demás no siguen ocupando la gráfica
            return [x for part in results for x in part]
        finally:
            self.ai.busy -= 1
            self.ai.last_used = time.monotonic()

    async def _ask(self, src: list[str], context: str, prev: list[str]) -> list[str] | None:
        payload = {"anime": context, "previous_lines_for_context": prev, "lines": src}
        try:
            r = await self.client.post(
                f"{self.ai.url}/api/chat",
                json={
                    "model": self.ai.model,
                    "stream": False,
                    "think": False,
                    "format": _schema(len(src)),
                    "keep_alive": "30m",
                    "options": {
                        "temperature": 0.2,
                        "num_ctx": 4096,
                        # Un modelo pequeño puede ponerse a repetir y no acabar nunca.
                        "num_predict": 200 + 80 * len(src),
                    },
                    "messages": [
                        {"role": "system", "content": SYSTEM},
                        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                    ],
                },
                timeout=ASK_TIMEOUT,
            )
        except httpx.HTTPError as e:
            raise TranslateError(f"IA local: {e}") from e
        if r.status_code != 200:
            raise TranslateError(f"IA local: HTTP {r.status_code}: {r.text[:200]}")
        try:
            got = json.loads(r.json()["message"]["content"])["lines"]
        except (KeyError, ValueError, TypeError):
            return None
        if not isinstance(got, list) or len(got) != len(src):
            return None
        return [str(x) for x in got]

    async def _batch(self, lines: list[str], context: str, prev: list[str]) -> list[str]:
        src = [to_plain(x) for x in lines]
        for _ in range(2 if len(lines) == self.batch else 1):
            got = await self._ask(src, context, prev)
            if got is not None:
                self._bad = 0
                return [from_plain(x) for x in got]
            self._bad += 1
            if self._bad >= MAX_BAD:
                raise TranslateError("la IA local no responde bien")
        if len(lines) == 1:
            log.info("IA local: una línea se queda sin traducir: %r", src[0][:60])
            return lines
        mid = len(lines) // 2
        return await self._batch(lines[:mid], context, prev) + await self._batch(
            lines[mid:], context, prev + src[:mid][-CONTEXT_LINES:]
        )

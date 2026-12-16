"""Traducción EN→ES de la pista inglesa del vídeo con un backend intercambiable."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx

from app import config


class TranslateError(Exception):
    pass


class QuotaExceeded(TranslateError):
    pass


@dataclass(frozen=True)
class Usage:
    used: int
    limit: int | None  # None = sin límite conocido

    @property
    def left(self) -> int | None:
        return None if self.limit is None else max(0, self.limit - self.used)


class Translator(Protocol):
    name: str

    async def translate(self, lines: list[str], context: str) -> list[str]:
        """Texto XML (`&<>` escapados, marcas `<x id="N"/>`) → mismo número de líneas."""
        ...

    async def usage(self) -> Usage | None: ...


def make_translator(client: httpx.AsyncClient) -> Translator | None:
    if config.TRANSLATOR == "deepl" and config.DEEPL_API_KEY:
        from app.subs.translate.deepl import DeepL

        return DeepL(client, config.DEEPL_API_KEY)
    return None


def make_translators(client: httpx.AsyncClient, ai=None) -> list[Translator]:  # noqa: ANN001
    """Backends en el orden de TRANSLATORS: `local` (IA en este PC, si está instalada) y
    `deepl` (si hay clave). TRANSLATOR vacío desactiva la traducción."""
    if not config.TRANSLATOR:
        return []
    out: list[Translator] = []
    for name in config.TRANSLATORS:
        if name == "local" and ai is not None and ai.available:
            from app.subs.translate.local import LocalLLM

            out.append(LocalLLM(client, ai, parallel=config.OLLAMA_PARALLEL))  # 0 = según la GPU
        elif name == "deepl" and config.DEEPL_API_KEY:
            from app.subs.translate.deepl import DeepL

            out.append(DeepL(client, config.DEEPL_API_KEY))
    return out

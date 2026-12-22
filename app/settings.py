"""Preferencias del usuario (las de la pestaña Opciones de la app), en data/settings.json."""

from __future__ import annotations

import json
from pathlib import Path

from app import config

DEFAULTS: dict = {
    "max_res": 2160,  # no elegir nada por encima (2160 = 4K)
    "min_res": 1080,  # lo que cuenta como "buena calidad"
    "priority": "es",  # es = subs en español primero | quality = máxima calidad (y se traduce)
    "spanish": "castellano",  # castellano | latino | any (pista del vídeo a elegir)
    "translator": "auto",  # auto (IA local y si no DeepL) | local | deepl | off
    "packs": True,  # permitir packs/batches en la elección automática
    "max_size_gb": 0,  # 0 = sin límite (por episodio; los packs no cuentan)
    "show_unplayable": True,  # en la lista, enseñar también lo bloqueado/no disponible
    "wait_subs": True,  # MPV arranca en pausa hasta tener los subs en español
    "auto_next": True,  # al acabar un episodio, MPV pasa solo al siguiente
    "audio_es": False,  # primero lo que tiene audio en español (doblaje)
}
_CHOICES = {
    "max_res": {2160, 1080, 720},
    "min_res": {2160, 1080, 720, 480},
    "priority": {"es", "quality"},
    "spanish": {"castellano", "latino", "any"},
    "translator": {"auto", "local", "deepl", "off"},
}


class Settings:
    def __init__(self, path: Path = config.DATA_DIR / "settings.json") -> None:
        self.path = Path(path)
        self.data = dict(DEFAULTS)
        try:
            self.data.update(self._clean(json.loads(self.path.read_text("utf-8"))))
        except (OSError, ValueError):
            pass

    def __getitem__(self, key: str):  # noqa: ANN204
        return self.data[key]

    @staticmethod
    def _clean(raw: dict) -> dict:
        out = {}
        for k, v in (raw or {}).items():
            if k not in DEFAULTS:
                continue
            default = DEFAULTS[k]
            try:
                v = type(default)(v) if not isinstance(default, bool) else bool(v)
            except (TypeError, ValueError):
                continue
            if k in _CHOICES and v not in _CHOICES[k]:
                continue
            if k == "max_size_gb" and not 0 <= v <= 500:
                continue
            out[k] = v
        return out

    def update(self, raw: dict) -> dict:
        self.data.update(self._clean(raw))
        if self.data["min_res"] > self.data["max_res"]:
            self.data["min_res"] = self.data["max_res"]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1), "utf-8")
        tmp.replace(self.path)
        return self.data


def translator_order(pref: str, available: list) -> list:  # noqa: ANN001
    """Traductores (ya creados) en el orden que pide la preferencia."""
    by = {t.name: t for t in available}
    order = {"auto": ["local", "deepl"], "local": ["local"], "deepl": ["deepl"], "off": []}
    return [by[n] for n in order.get(pref, ["local", "deepl"]) if n in by]

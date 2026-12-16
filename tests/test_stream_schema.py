"""Valida la respuesta de /stream contra el esquema oficial de Stream
(stremio-addon-sdk docs/api/responses/stream.md) y las reglas de stremio-core."""

from typing import Annotated

import pytest
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    ValidationError,
    model_validator,
)

from tests.test_main import _client

Strict = ConfigDict(extra="forbid", strict=True)
SOURCES = ("url", "ytId", "infoHash", "externalUrl", "nzbUrl")


class Subtitle(BaseModel):
    model_config = Strict
    id: StrictStr
    url: AnyHttpUrl
    lang: StrictStr


class BehaviorHints(BaseModel):
    model_config = Strict
    countryWhitelist: list[StrictStr] | None = None
    notWebReady: StrictBool | None = None
    bingeGroup: StrictStr | None = None
    proxyHeaders: dict[str, dict[str, StrictStr]] | None = None
    videoHash: StrictStr | None = None
    videoSize: Annotated[StrictInt, Field(ge=0)] | None = None
    filename: StrictStr | None = None


class Stream(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, populate_by_name=True)
    url: AnyHttpUrl | None = None
    ytId: StrictStr | None = None
    infoHash: StrictStr | None = None
    fileIdx: StrictInt | None = None
    externalUrl: AnyHttpUrl | None = None
    nzbUrl: AnyHttpUrl | None = None
    name: StrictStr | None = None
    title: StrictStr | None = None
    description: StrictStr | None = None
    subtitles: list[Subtitle] | None = None
    sources: list[StrictStr] | None = None
    behaviorHints: BehaviorHints | None = None

    @model_validator(mode="before")
    @classmethod
    def core_rules(cls, data: dict) -> dict:
        present = [s for s in SOURCES if data.get(s) is not None]
        if len(present) != 1:
            raise ValueError(f"debe haber exactamente una fuente, hay {present}")
        # stremio-core: description tiene alias "title" → ambos = "duplicate field".
        if "title" in data and "description" in data:
            raise ValueError("title y description a la vez: stremio-core descarta la respuesta")
        return data


class StreamResponse(BaseModel):
    model_config = Strict
    streams: list[Stream]


def test_validator_rejects_title_and_description() -> None:
    bad = {"url": "http://127.0.0.1:7000/x", "title": "a", "description": "a"}
    with pytest.raises(ValidationError):
        Stream.model_validate(bad)


def test_validator_rejects_unknown_hint() -> None:
    bad = {"url": "http://127.0.0.1:7000/x", "behaviorHints": {"foo": 1}}
    with pytest.raises(ValidationError):
        Stream.model_validate(bad)


def test_stream_response_matches_schema(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        r = c.get("/stream/series/kitsu:49240:5.json")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/json; charset=utf-8"
    assert r.headers["access-control-allow-origin"] == "*"
    body = r.json()
    assert body["streams"]
    StreamResponse.model_validate(body)
    for s in body["streams"]:
        assert all(v is not None for v in s.values()), "sin valores null"


def test_cors_without_origin_header(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        for path in ("/manifest.json", "/stream/series/tt1:1:1.json"):
            assert c.get(path).headers["access-control-allow-origin"] == "*"

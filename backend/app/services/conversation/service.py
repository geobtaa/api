"""Stateless, catalog-grounded conversation. The browser owns the transcript."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import catalog
from .provider import Provider, Usage
from .research import State

Message = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]
ResourceId = Annotated[str, StringConstraints(min_length=1, max_length=300)]


class Exchange(BaseModel, extra="forbid"):
    question: Message
    recommendation_ids: list[ResourceId] = Field(default_factory=list, max_length=10)


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    research: State | None = None
    message: Message
    history: list[Exchange] = Field(default_factory=list, max_length=6)
    search_params: str = Field(default="", max_length=8192)
    selected_ids: list[ResourceId] = Field(default_factory=list, max_length=5)
    mode: Literal["auto", "ask", "keyword"] = "auto"


class CatalogRecord(BaseModel):
    id: str
    title: str
    url: str
    reason: str


class SearchAttempt(BaseModel):
    term: str
    hits: int
    filters: catalog.Pairs


class Discovery(BaseModel):
    records: list[CatalogRecord]
    attempts: list[SearchAttempt]


class Reply(BaseModel):
    discovery: Discovery | None = None
    research: State | None = None
    status: Literal["clarify", "empty", "keyword", "results", "guidance"]
    message: str | None = None
    search_url: str
    search_params: catalog.Pairs
    usage: Usage


async def respond(turn: Turn, theme: catalog.Pairs, provider: Provider) -> Reply:
    from . import simple

    return await simple.respond(turn, theme, provider)

"""Planner types and bounded, browser-provided conversation state."""

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from . import catalog


class Need(BaseModel, extra="forbid"):
    term: str
    retries: list[str]


class Area(BaseModel, extra="forbid"):
    name: str
    parent: str
    kind: Literal["state", "settlement", "district", "feature", "region", "country", "unknown"]


TimeRole = Literal["publication", "observation", "attribute", "event", "unspecified"]


class Plan(catalog.Proposal):
    subject_changed: bool
    references: list[int]
    reference_turn: int
    needs: list[Need]
    method: Literal["overlay", "join", "change", "measure", "visual", "historical", ""]


class Target(Need):
    label: str
    first: int | None
    last: int | None


class Strategy(Plan):
    needs: list[Target]
    goal: str
    intent: Literal["search", "inspect", "method", "adjust", "new"]
    area_type: Literal["state", "settlement", "feature", "unsure"]
    implied_region: str | None
    advice: str


class SearchTerm(BaseModel, extra="forbid"):
    """Only the query and date bounds are needed for follow-ups."""

    term: str
    first: int | None
    last: int | None


class State(BaseModel, extra="forbid"):
    areas: list[Area] = Field(default_factory=list, max_length=3)
    time_role: TimeRole = "unspecified"

    @field_validator("areas")
    @classmethod
    def validate_areas(cls, items):
        for item in items:
            if not item.name or any(
                len(v) > 80 or catalog.simple_keywords(v) != v for v in (item.name, item.parent)
            ):
                raise ValueError("Invalid area")
        return items

    needs: list[SearchTerm] = Field(default_factory=list, max_length=3)
    topic: str = Field(default="", max_length=220)
    place: str = Field(default="", max_length=250)
    years: list[str] = Field(default_factory=list, max_length=2)
    classes: list[str] = Field(default_factory=list, max_length=5)
    references: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("needs")
    @classmethod
    def validate_targets(cls, items):
        for item in items:
            t = item.term
            if not t or len(t) > 100 or catalog.simple_keywords(t) != t:
                raise ValueError("Invalid search term")
        return items


def clean_keywords(value, limit):
    # Truncation and punctuation removal can expose a standalone operator.
    text = " ".join(re.sub(r"[^\w\s.,’'-]", " ", value).split())[:limit]
    return catalog.simple_keywords(re.sub(r"\b(?:AND|OR|NOT)\b", " ", text))


def clean(value, message):
    excluded = re.findall(
        r"\b(?:without requiring|drop|omit|remove) (?:the (?:word|term) )?[\"'‘“]?(\w+)",
        message,
        re.I,
    )
    for word in excluded:
        value = re.sub(rf"\b{re.escape(word)}\b", "", value, flags=re.I)
    return clean_keywords(re.sub(r"\d+(?:\.\d+)?\s*%", " ", value), 100)


def replace_query(pairs, query):
    return [(k, v) for k, v in pairs if k != "q"] + [("q", query)]


def state(pairs, *, needs=(), areas=(), time_role="unspecified", references=()):
    p = dict(pairs)
    return State(
        areas=list(areas),
        time_role=time_role,
        needs=[SearchTerm(term=n.term, first=n.first, last=n.last) for n in needs],
        topic=p.get("q", "")[:220],
        place=(p.get(catalog.SPATIAL) or p.get("geo_label", ""))[:250],
        years=[p.get(catalog.YEAR + "[" + k + "]", "") for k in ("start", "end")],
        classes=[v for k, v in pairs if k == catalog.CLASS_KEY][:5],
        references=list(dict.fromkeys(references))[:10],
    )

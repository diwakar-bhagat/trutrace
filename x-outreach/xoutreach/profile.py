"""The candidate profile: criteria, limits, and the only facts a DM may use."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

KINDS = {"proof", "link", "ask", "context"}
RESERVED_IDS = {"post"}


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class Fact:
    id: str
    kind: str
    text: str


@dataclass
class Profile:
    want: list[str]
    avoid: list[str]
    notes: str
    min_score: int
    daily_draft_cap: int
    author_cooldown_days: int
    max_post_age_days: int
    facts: dict[str, Fact]

    def by_kind(self, kind: str) -> list[Fact]:
        return [f for f in self.facts.values() if f.kind == kind]

    def placeholders(self) -> list[str]:
        return [f.id for f in self.facts.values() if f.text.strip().upper().startswith("TODO")]


def _str_list(value, name: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ProfileError(f"{name} must be a list of strings")
    return [v.strip() for v in value if v.strip()]


def _int(value, name: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ProfileError(f"{name} must be an integer between {low} and {high}")
    return value


def parse_profile(data: dict) -> Profile:
    criteria = data.get("criteria") or {}
    limits = data.get("limits") or {}

    want = _str_list(criteria.get("want", []), "criteria.want")
    if not want:
        raise ProfileError("criteria.want needs at least one keyword")
    avoid = _str_list(criteria.get("avoid", []), "criteria.avoid")
    notes = str(criteria.get("notes", "")).strip()

    facts: dict[str, Fact] = {}
    for raw in data.get("facts") or []:
        fid = str(raw.get("id", "")).strip()
        kind = str(raw.get("kind", "")).strip()
        text = str(raw.get("text", "")).strip()
        if not fid or fid in RESERVED_IDS:
            raise ProfileError(f"fact id {fid!r} is empty or reserved")
        if fid in facts:
            raise ProfileError(f"duplicate fact id {fid!r}")
        if kind not in KINDS:
            raise ProfileError(f"fact {fid}: kind must be one of {sorted(KINDS)}")
        if not text:
            raise ProfileError(f"fact {fid}: text is empty")
        facts[fid] = Fact(fid, kind, text)

    profile = Profile(
        want=want,
        avoid=avoid,
        notes=notes,
        min_score=_int(criteria.get("min_score", 8), "criteria.min_score", 1, 10),
        daily_draft_cap=_int(limits.get("daily_draft_cap", 15), "limits.daily_draft_cap", 1, 50),
        author_cooldown_days=_int(
            limits.get("author_cooldown_days", 30), "limits.author_cooldown_days", 0, 365
        ),
        max_post_age_days=_int(limits.get("max_post_age_days", 7), "limits.max_post_age_days", 1, 90),
        facts=facts,
    )
    if not profile.by_kind("proof"):
        raise ProfileError("add at least one fact with kind = 'proof'")
    if not profile.by_kind("ask"):
        raise ProfileError("add at least one fact with kind = 'ask'")
    return profile


def load_profile(path: str | Path) -> Profile:
    path = Path(path)
    if not path.exists():
        raise ProfileError(f"{path} not found; run `python -m xoutreach init` first")
    with path.open("rb") as handle:
        return parse_profile(tomllib.load(handle))

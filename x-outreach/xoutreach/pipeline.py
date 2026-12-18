"""score -> draft -> validate -> queue. Never sends."""

from __future__ import annotations

import json
from datetime import datetime

from . import db as store
from .llm import Provider, ProviderError
from .profile import Profile, ProfileError
from .validate import validate_draft

MAX_CONSECUTIVE_ERRORS = 3


def run_pipeline(
    db,
    profile: Profile,
    provider: Provider,
    *,
    now: datetime | None = None,
    limit: int | None = None,
    max_attempts: int = 2,
    allow_placeholders: bool = False,
) -> dict[str, int]:
    now = now or store.utcnow()
    placeholders = profile.placeholders()
    if placeholders and not allow_placeholders:
        raise ProfileError(
            f"profile facts still contain TODO placeholders: {placeholders}. "
            "A draft built on those would be sent under your name."
        )

    counts = {"scored": 0, "filtered": 0, "drafted": 0, "draft_failed": 0, "cooldown": 0, "errors": 0}
    streak = 0

    for row in store.by_status(db, "new", limit):
        post = dict(row)
        try:
            result = provider.score(post, profile)
            streak = 0
        except ProviderError:
            counts["errors"] += 1
            streak += 1
            if streak >= MAX_CONSECUTIVE_ERRORS:
                break
            continue
        keep = result["score"] >= profile.min_score
        store.set_score(db, post["id"], result["score"], result["reason"], result["red_flags"], keep)
        counts["scored" if keep else "filtered"] += 1

    streak = 0
    for row in store.by_status(db, "scored"):
        post = dict(row)
        if store.drafted_today(db, now) >= profile.daily_draft_cap:
            break
        if store.author_blocked(db, post["handle"], post["id"], profile.author_cooldown_days, now):
            store.set_status(db, post["id"], "skipped", "author cooldown")
            counts["cooldown"] += 1
            continue

        issues: list[str] = []
        accepted = None
        provider_failed = False
        for _ in range(max_attempts):
            try:
                draft = provider.draft(post, profile, issues or None)
                streak = 0
            except ProviderError:
                counts["errors"] += 1
                streak += 1
                provider_failed = True
                break
            issues, text = validate_draft(draft, profile, post)
            if not issues:
                accepted = (text, draft["lines"])
                break
        if accepted:
            store.set_draft(db, post["id"], accepted[0], accepted[1], now)
            counts["drafted"] += 1
        elif provider_failed:
            pass  # transient: leave it 'scored' so the next run retries it
        else:
            store.set_status(db, post["id"], "draft_failed", "; ".join(issues)[:500])
            counts["draft_failed"] += 1
        if streak >= MAX_CONSECUTIVE_ERRORS:
            break
    return counts


def red_flags(row) -> list[str]:
    try:
        return json.loads(row["red_flags"] or "[]")
    except json.JSONDecodeError:
        return []

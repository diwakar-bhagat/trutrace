"""Load posts you collected yourself (X search export, Apify dump, CSV, JSON, JSONL).

This does no scraping. Collect posts by running the search URLs from
`python -m xoutreach queries` in your own browser, or export them from a tool
you are allowed to use, then feed the file here.
"""

from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

ALIASES = {
    "id": ["id", "id_str", "tweet_id", "tweetId"],
    "url": ["url", "twitterUrl", "tweet_url", "link"],
    "text": ["text", "fullText", "full_text", "content"],
    "handle": ["author.userName", "author.username", "user.screen_name", "username", "userName", "handle"],
    "author_name": ["author.name", "user.name", "name", "author_name"],
    "bio": ["author.description", "author.bio", "user.description", "bio", "description"],
    "created_at": ["createdAt", "created_at", "date"],
    "likes": ["likeCount", "favorite_count", "likes", "like_count"],
    "is_reply": ["isReply", "is_reply"],
    "is_retweet": ["isRetweet", "retweeted", "is_retweet"],
}


def _dig(record: dict, path: str):
    if path in record:  # flat key, e.g. CSV column named "author.userName"
        return record[path]
    value = record
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def _pick(record: dict, field: str):
    for path in ALIASES[field]:
        value = _dig(record, path)
        if value not in (None, ""):
            return value
    return None


def _truthy(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes"}
    return bool(value)


def parse_time(value) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%a %b %d %H:%M:%S %z %Y",):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def normalize(record: dict) -> tuple[dict | None, str | None]:
    """Return (post, None) or (None, reason it was skipped)."""
    post_id = _pick(record, "id")
    text = _pick(record, "text")
    handle = _pick(record, "handle")
    if not (post_id and text and handle):
        return None, "missing id, text or handle"
    if _truthy(_pick(record, "is_reply")):
        return None, "reply"
    if _truthy(_pick(record, "is_retweet")) or str(text).startswith("RT @"):
        return None, "retweet"
    handle = str(handle).lstrip("@")
    created = parse_time(_pick(record, "created_at"))
    try:
        likes = int(_pick(record, "likes") or 0)
    except (TypeError, ValueError):
        likes = 0
    return {
        "id": str(post_id),
        "url": str(_pick(record, "url") or f"https://x.com/{handle}/status/{post_id}"),
        "handle": handle,
        "author_name": _pick(record, "author_name"),
        "bio": _pick(record, "bio"),
        "text": str(text),
        "created_at": created.isoformat(timespec="seconds") if created else None,
        "likes": likes,
    }, None


def read_records(path: str | Path) -> list[dict]:
    path = Path(path)
    raw = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return list(csv.DictReader(raw.splitlines()))
    if suffix == ".jsonl":
        return [json.loads(line) for line in raw.splitlines() if line.strip()]
    data = json.loads(raw)
    if isinstance(data, dict):
        data = data.get("items") or data.get("tweets") or data.get("data") or [data]
    if not isinstance(data, list):
        raise ValueError(f"{path}: expected a list of posts")
    return data


def load_posts(path: str | Path, max_age_days: int, now: datetime) -> tuple[list[dict], dict[str, int]]:
    posts: list[dict] = []
    skipped: dict[str, int] = {}
    cutoff = now - timedelta(days=max_age_days)
    for record in read_records(path):
        post, reason = normalize(record)
        if post is None:
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        created = parse_time(post["created_at"])
        if created and created < cutoff:
            skipped["too old"] = skipped.get("too old", 0) + 1
            continue
        posts.append(post)
    return posts, skipped


URL_RE = re.compile(r"https?://[^\s)>\]]+")


def urls_in(text: str) -> list[str]:
    return [u.rstrip(".,;:!?") for u in URL_RE.findall(text or "")]

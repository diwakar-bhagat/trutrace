"""Turn the search operator pack into X search URLs you open in your own browser."""

from __future__ import annotations

import tomllib
from pathlib import Path
from urllib.parse import quote


def search_url(query: str) -> str:
    return f"https://x.com/search?q={quote(query, safe='')}&src=typed_query&f=live"


def load_queries(path: str | Path) -> list[tuple[str, str]]:
    with Path(path).open("rb") as handle:
        data = tomllib.load(handle)
    out = []
    for entry in data.get("query", []):
        name, query = str(entry.get("name", "")).strip(), str(entry.get("q", "")).strip()
        if name and query:
            out.append((name, query))
    return out

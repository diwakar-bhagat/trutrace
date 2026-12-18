"""The gate between a model's draft and your review queue.

A draft is accepted only if every claim traces to something you wrote down:
each line cites fact ids, and any number or URL in a line must literally appear
in a cited fact or in the post being answered. This is deterministic on purpose;
a second model judging the first would not give you that guarantee.
"""

from __future__ import annotations

import re

from .ingest import urls_in
from .profile import Profile

BANNED = (
    "hope this finds you well",
    "i came across your profile",
    "i'm reaching out",
    "i am reaching out",
    "passionate about",
    "synergy",
)
NUMBER_RE = re.compile(r"\d[\d,.]*")
HANDLE_RE = re.compile(r"@(\w+)")
MAX_LINE = 220
MAX_TOTAL = 500


def _num(token: str) -> str:
    return token.strip(",.").replace(",", "")


def _numbers(text: str) -> set[str]:
    return {n for n in (_num(t) for t in NUMBER_RE.findall(text)) if n}


def validate_draft(draft: dict, profile: Profile, post: dict) -> tuple[list[str], str]:
    """Return (issues, final_text). Empty issues means the draft may be queued."""
    issues: list[str] = []
    lines = draft.get("lines") if isinstance(draft, dict) else None
    if not isinstance(lines, list) or len(lines) != 3:
        return ["draft must have exactly 3 lines"], ""

    texts: list[str] = []
    for index, line in enumerate(lines, start=1):
        if not isinstance(line, dict) or not isinstance(line.get("text"), str):
            return [f"line {index} is malformed"], ""
        cited = line.get("facts")
        if not isinstance(cited, list) or not cited or not all(isinstance(c, str) for c in cited):
            issues.append(f"line {index} cites no facts")
            cited = []
        unknown = [c for c in cited if c != "post" and c not in profile.facts]
        if unknown:
            issues.append(f"line {index} cites unknown fact ids {unknown}")

        text = line["text"].strip()
        texts.append(text)
        if not text:
            issues.append(f"line {index} is empty")
        if len(text) > MAX_LINE:
            issues.append(f"line {index} is over {MAX_LINE} characters")

        allowed = post["text"] if "post" in cited else ""
        allowed += " " + " ".join(profile.facts[c].text for c in cited if c in profile.facts)
        stray_numbers = sorted(_numbers(text) - _numbers(allowed))
        if stray_numbers:
            issues.append(f"line {index} has numbers not in its cited facts: {stray_numbers}")
        stray_urls = [u for u in urls_in(text) if u not in urls_in(allowed)]
        if stray_urls:
            issues.append(f"line {index} has URLs not in its cited facts: {stray_urls}")
        stray_handles = [
            h for h in HANDLE_RE.findall(text) if h.lower() not in {post["handle"].lower()}
        ]
        if stray_handles:
            issues.append(f"line {index} mentions handles it should not: {stray_handles}")

        kinds = {profile.facts[c].kind for c in cited if c in profile.facts}
        if index == 1 and "post" not in cited:
            issues.append("line 1 must reference the post")
        if index == 2 and "proof" not in kinds:
            issues.append("line 2 must cite a proof fact")
        if index == 3 and "ask" not in kinds:
            issues.append("line 3 must cite an ask fact")

    final = "\n\n".join(texts)
    lowered = final.lower()
    for phrase in BANNED:
        if phrase in lowered:
            issues.append(f"contains banned phrase {phrase!r}")
    if len(final) > MAX_TOTAL:
        issues.append(f"total length {len(final)} is over {MAX_TOTAL}")
    return issues, final

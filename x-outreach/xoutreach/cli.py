"""Command line. Nothing here sends a DM: you send, then tell the queue you did."""

from __future__ import annotations

import argparse
import shutil
import sys
import webbrowser
from pathlib import Path

from . import db as store
from .ingest import load_posts
from .llm import ProviderError, get_provider
from .pipeline import red_flags, run_pipeline
from .profile import ProfileError, load_profile
from .queries import load_queries, search_url

ROOT = Path(__file__).resolve().parent.parent


def cmd_init(args) -> int:
    target = Path(args.profile)
    if target.exists():
        print(f"{target} already exists; leaving it alone")
    else:
        shutil.copy(ROOT / "profile.example.toml", target)
        print(f"created {target}: replace every TODO before running `run`")
    store.connect(args.db).close()
    print(f"database ready at {args.db}")
    return 0


def cmd_queries(args) -> int:
    for name, query in load_queries(args.queries):
        print(f"# {name}\n{search_url(query)}\n")
    print("Open these in your own browser, then export or copy the posts into a JSON/CSV file.")
    return 0


def cmd_ingest(args) -> int:
    profile = load_profile(args.profile)
    now = store.utcnow()
    posts, skipped = load_posts(args.file, profile.max_post_age_days, now)
    db = store.connect(args.db)
    added = sum(store.insert_post(db, post, now) for post in posts)
    print(f"read {len(posts)} usable posts, {added} new, {len(posts) - added} already known")
    for reason, n in sorted(skipped.items()):
        print(f"  skipped {n}: {reason}")
    return 0


def cmd_run(args) -> int:
    profile = load_profile(args.profile)
    provider = get_provider(args.provider)
    db = store.connect(args.db)
    counts = run_pipeline(
        db, profile, provider, limit=args.limit, allow_placeholders=args.allow_placeholders
    )
    print("  ".join(f"{k}={v}" for k, v in counts.items()))
    print("next: python -m xoutreach review")
    return 0


def cmd_review(args) -> int:
    db = store.connect(args.db)
    rows = store.by_status(db, "drafted")
    if not rows:
        print("nothing to review")
        return 0
    for position, row in enumerate(rows, start=1):
        print(f"\n[{position}/{len(rows)}] @{row['handle']}  score {row['score']}  {row['url']}")
        print(f"post: {row['text'][:280]}")
        flags = red_flags(row)
        if flags:
            print(f"flags: {', '.join(flags)}")
        print(f"\n--- draft (copy it, send it yourself in X) ---\n{row['draft']}\n----------------------------------------------")
        while True:
            choice = input("[o]pen post  [s]ent  [k]skip  [q]uit > ").strip().lower()
            if choice == "o":
                webbrowser.open(row["url"])
            elif choice == "s":
                store.set_status(db, row["id"], "sent")
                break
            elif choice == "k":
                store.set_status(db, row["id"], "skipped", "skipped in review")
                break
            elif choice == "q":
                return 0
    return 0


def cmd_stats(args) -> int:
    db = store.connect(args.db)
    for status, n in sorted(store.stats(db).items()):
        print(f"{status:14} {n}")
    print(f"drafted today  {store.drafted_today(db, store.utcnow())}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="xoutreach", description=__doc__)
    parser.add_argument("--db", default="outreach.db")
    parser.add_argument("--profile", default="profile.toml")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="create profile.toml and the database").set_defaults(fn=cmd_init)

    q = sub.add_parser("queries", help="print X search URLs to open in your browser")
    q.add_argument("--queries", default=str(ROOT / "queries.toml"))
    q.set_defaults(fn=cmd_queries)

    i = sub.add_parser("ingest", help="load posts you collected (JSON, JSONL or CSV)")
    i.add_argument("file")
    i.set_defaults(fn=cmd_ingest)

    r = sub.add_parser("run", help="score new posts and draft DMs for the good ones")
    r.add_argument("--provider", choices=["anthropic", "offline"], default="anthropic")
    r.add_argument("--limit", type=int, default=None, help="max new posts to score this run")
    r.add_argument("--allow-placeholders", action="store_true", help="demo only")
    r.set_defaults(fn=cmd_run)

    sub.add_parser("review", help="walk the drafts; you send them by hand").set_defaults(fn=cmd_review)
    sub.add_parser("stats", help="queue counts").set_defaults(fn=cmd_stats)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (ProfileError, ProviderError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

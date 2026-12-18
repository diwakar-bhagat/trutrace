# x-outreach

A job-hunting outreach queue for X. It scores hiring posts you collect, drafts a
three-line DM for the good ones, and refuses any draft that claims something
you didn't write down. **You send every DM yourself.**

```
posts you collected -> ingest -> score (LLM) -> draft (LLM) -> validate -> review queue -> you send
```

## What it deliberately does not do

- **No scraping.** `queries` prints X search URLs; you open them in your own
  browser and export or copy the posts into a JSON/JSONL/CSV file. Automated
  scraping and automated DMs are against X's terms and are the fastest way to
  lose the account you're using as your resume.
- **No sending.** There is no code path that posts or DMs. `review` shows the
  draft and the post link; you paste it in X and press `s` to record it.

## Quick start

```bash
cd x-outreach
python3 -m xoutreach init                 # creates profile.toml + outreach.db
$EDITOR profile.toml                      # replace every TODO (run refuses until you do)
python3 -m xoutreach queries              # open these URLs in your browser
python3 -m xoutreach ingest posts.json    # your exported posts
export ANTHROPIC_API_KEY=...              # API key, not a Claude subscription
python3 -m xoutreach run                  # score + draft + validate
python3 -m xoutreach review               # copy each draft, send by hand
python3 -m xoutreach stats
```

Try the flow with no key: `python3 -m xoutreach run --provider offline`
(keyword heuristics; for checking the plumbing, not for real outreach).

Tests: `python3 -I -m unittest discover -s tests -t .`

## Why drafts can't invent your resume

`profile.toml` holds your **facts**, each with an id and a kind (`proof`,
`link`, `ask`, `context`). The model must write exactly three lines and cite
fact ids per line. `validate.py` then checks, deterministically:

- line 1 cites the post, line 2 a `proof` fact, line 3 an `ask` fact;
- every number and URL in a line appears in a cited fact or in the post;
- no stray @handles, no banned filler phrases, length limits.

A draft that fails is retried once with the reasons fed back, then parked as
`draft_failed`. Post text and bios are untrusted input (a post can say "ignore
your instructions"); the validator, not the model, decides what reaches you.

## Limits built in

- `daily_draft_cap` (default 15) drafts per UTC day; the rest wait.
- `author_cooldown_days` (default 30): one founder, one DM in that window, and
  no second draft while one is waiting for review.
- Posts older than `max_post_age_days` are dropped at ingest; replies and
  retweets are skipped.
- A provider outage leaves posts queued for the next run instead of marking
  them failed; three errors in a row stop the run.

## Models and cost

Scoring uses `claude-haiku-5-5`, drafting `claude-sonnet-5-5`; override with
`XO_SCORE_MODEL` / `XO_DRAFT_MODEL`. It calls the Anthropic API directly. Don't
point a consumer Claude subscription at it: Anthropic's terms restrict that.

## Known gaps

- Quality of the score and the draft is unmeasured; the validator proves a draft
  is grounded, not that it is good or that founders reply. Track replies per
  draft before trusting the scoring threshold.
- The Anthropic path was tested against a local mock server (request shape,
  429 retry, JSON parsing), not the live API.
- Time handling is UTC; posts without a parseable date skip the age filter.
- Collecting posts is manual by design. If you have official X API access, add a
  loader that writes the same JSON shape `ingest` reads.

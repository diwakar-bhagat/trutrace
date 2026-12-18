import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from xoutreach import db as store
from xoutreach.ingest import load_posts, normalize
from xoutreach.llm import OfflineProvider, Provider, ProviderError
from xoutreach.pipeline import run_pipeline
from xoutreach.profile import ProfileError, parse_profile
from xoutreach.queries import search_url
from xoutreach.validate import validate_draft

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


def profile_data(**overrides):
    data = {
        "criteria": {"want": ["founding engineer", "applied ai"], "avoid": ["unpaid"], "min_score": 8},
        "limits": {"daily_draft_cap": 15, "author_cooldown_days": 30, "max_post_age_days": 7},
        "facts": [
            {"id": "p1", "kind": "proof", "text": "I shipped an eval harness with 103 tests."},
            {"id": "l1", "kind": "link", "text": "Repo: https://example.dev/harness"},
            {"id": "a1", "kind": "ask", "text": "Happy to send a 60-second Loom if useful."},
        ],
    }
    data.update(overrides)
    return data


def make_post(n=1, handle="founder_one", text="We are hiring a founding engineer, remote, applied ai stack.", **kw):
    post = {
        "id": str(n),
        "url": f"https://x.com/{handle}/status/{n}",
        "handle": handle,
        "author_name": "Fictional Founder",
        "bio": "building things",
        "text": text,
        "created_at": (NOW - timedelta(days=1)).isoformat(),
        "likes": 10 + n,
    }
    post.update(kw)
    return post


def good_draft():
    return {
        "lines": [
            {"text": "Saw your post on the founding engineer role.", "facts": ["post"]},
            {"text": "I shipped an eval harness with 103 tests.", "facts": ["p1"]},
            {"text": "Happy to send a 60-second Loom if useful.", "facts": ["a1"]},
        ]
    }


class ProfileTests(unittest.TestCase):
    def test_requires_proof_and_ask(self):
        data = profile_data()
        data["facts"] = [data["facts"][0]]
        with self.assertRaises(ProfileError):
            parse_profile(data)

    def test_rejects_reserved_and_duplicate_ids(self):
        data = profile_data()
        data["facts"][0]["id"] = "post"
        with self.assertRaises(ProfileError):
            parse_profile(data)
        data = profile_data()
        data["facts"][1]["id"] = "p1"
        with self.assertRaises(ProfileError):
            parse_profile(data)

    def test_placeholders_detected(self):
        data = profile_data()
        data["facts"][0]["text"] = "TODO: fill me"
        self.assertEqual(parse_profile(data).placeholders(), ["p1"])


class IngestTests(unittest.TestCase):
    def test_apify_style_record(self):
        post, reason = normalize(
            {
                "id": 9,
                "url": "https://x.com/a/status/9",
                "text": "hiring",
                "author": {"userName": "a", "name": "A", "description": "bio"},
                "likeCount": "12",
                "createdAt": "Wed Dec 17 10:00:00 +0000 2026",
            }
        )
        self.assertIsNone(reason)
        self.assertEqual((post["handle"], post["likes"], post["bio"]), ("a", 12, "bio"))
        self.assertTrue(post["created_at"].startswith("2026-12-17"))

    def test_skips_replies_retweets_and_incomplete(self):
        base = {"id": 1, "text": "x", "author": {"userName": "a"}}
        self.assertEqual(normalize({**base, "isReply": True})[1], "reply")
        self.assertEqual(normalize({**base, "text": "RT @b: x"})[1], "retweet")
        self.assertEqual(normalize({"id": 1})[1], "missing id, text or handle")

    def test_age_filter_and_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = (NOW - timedelta(days=30)).isoformat()
            new = (NOW - timedelta(days=1)).isoformat()
            rows = [
                {"id": "1", "text": "a", "username": "u1", "created_at": old},
                {"id": "2", "text": "b", "username": "u2", "created_at": new},
            ]
            path = Path(tmp) / "posts.jsonl"
            path.write_text("\n".join(json.dumps(r) for r in rows))
            posts, skipped = load_posts(path, 7, NOW)
            self.assertEqual([p["id"] for p in posts], ["2"])
            self.assertEqual(skipped, {"too old": 1})


class ValidateTests(unittest.TestCase):
    def setUp(self):
        self.profile = parse_profile(profile_data())
        self.post = make_post()

    def check(self, draft):
        return validate_draft(draft, self.profile, self.post)[0]

    def test_accepts_grounded_draft(self):
        issues, text = validate_draft(good_draft(), self.profile, self.post)
        self.assertEqual(issues, [])
        self.assertIn("103 tests", text)

    def test_rejects_invented_number(self):
        draft = good_draft()
        draft["lines"][1]["text"] = "I shipped an eval harness with 400 tests."
        self.assertTrue(any("numbers" in i for i in self.check(draft)))

    def test_rejects_unknown_fact_and_missing_roles(self):
        draft = good_draft()
        draft["lines"][1]["facts"] = ["zz"]
        issues = self.check(draft)
        self.assertTrue(any("unknown fact ids" in i for i in issues))
        self.assertTrue(any("proof" in i for i in issues))

    def test_rejects_uncited_line_and_wrong_shape(self):
        draft = good_draft()
        draft["lines"][0]["facts"] = []
        self.assertTrue(any("cites no facts" in i for i in self.check(draft)))
        self.assertEqual(self.check({"lines": []}), ["draft must have exactly 3 lines"])

    def test_rejects_url_not_in_cited_facts(self):
        draft = good_draft()
        draft["lines"][1]["text"] = "I shipped an eval harness with 103 tests: https://evil.example/x"
        self.assertTrue(any("URLs" in i for i in self.check(draft)))

    def test_allows_url_from_cited_fact(self):
        draft = good_draft()
        draft["lines"][1] = {
            "text": "Repo: https://example.dev/harness, 103 tests.",
            "facts": ["p1", "l1"],
        }
        self.assertEqual(self.check(draft), [])

    def test_rejects_banned_phrase_and_length(self):
        draft = good_draft()
        draft["lines"][0]["text"] = "Hope this finds you well, saw the founding engineer role."
        self.assertTrue(any("banned" in i for i in self.check(draft)))
        draft = good_draft()
        draft["lines"][0]["text"] = "x" * 230
        self.assertTrue(any("over 220" in i for i in self.check(draft)))

    def test_rejects_prompt_injection_style_handle(self):
        draft = good_draft()
        draft["lines"][0]["text"] = "Saw your post, also cc @someone_else."
        self.assertTrue(any("handles" in i for i in self.check(draft)))


class ScriptedProvider(Provider):
    name = "scripted"

    def __init__(self, scores, drafts=None, fail_draft=False):
        self.scores = scores
        self.drafts = drafts or [good_draft()]
        self.fail_draft = fail_draft
        self.draft_calls = 0

    def score(self, post, profile):
        return {"score": self.scores[post["id"]], "reason": "r", "red_flags": []}

    def draft(self, post, profile, issues=None):
        if self.fail_draft:
            raise ProviderError("down")
        value = self.drafts[min(self.draft_calls, len(self.drafts) - 1)]
        self.draft_calls += 1
        return value


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.db = store.connect(":memory:")
        self.profile = parse_profile(profile_data())

    def add(self, *posts):
        for post in posts:
            store.insert_post(self.db, post, NOW)

    def test_low_scores_filtered_high_drafted(self):
        self.add(make_post(1, "a"), make_post(2, "b"))
        provider = ScriptedProvider({"1": 9, "2": 4})
        counts = run_pipeline(self.db, self.profile, provider, now=NOW)
        self.assertEqual((counts["drafted"], counts["filtered"]), (1, 1))
        self.assertEqual(store.stats(self.db), {"drafted": 1, "filtered": 1})

    def test_ingest_dedupes(self):
        self.assertTrue(store.insert_post(self.db, make_post(1), NOW))
        self.assertFalse(store.insert_post(self.db, make_post(1), NOW))

    def test_daily_cap_leaves_rest_scored(self):
        profile = parse_profile(profile_data(limits={"daily_draft_cap": 2}))
        self.add(*[make_post(n, f"h{n}") for n in range(1, 5)])
        provider = ScriptedProvider({str(n): 9 for n in range(1, 5)})
        counts = run_pipeline(self.db, profile, provider, now=NOW)
        self.assertEqual(counts["drafted"], 2)
        self.assertEqual(store.stats(self.db), {"drafted": 2, "scored": 2})
        # next day the remainder is picked up
        run_pipeline(self.db, profile, provider, now=NOW + timedelta(days=1))
        self.assertEqual(store.stats(self.db).get("drafted"), 4)

    def test_author_cooldown_blocks_second_post_and_recent_sent(self):
        self.add(make_post(1, "same"), make_post(2, "same"))
        provider = ScriptedProvider({"1": 9, "2": 9})
        counts = run_pipeline(self.db, self.profile, provider, now=NOW)
        self.assertEqual((counts["drafted"], counts["cooldown"]), (1, 1))
        drafted = store.by_status(self.db, "drafted")[0]["id"]
        store.set_status(self.db, drafted, "sent", now=NOW)
        self.add(make_post(3, "same"))
        counts = run_pipeline(self.db, self.profile, ScriptedProvider({"3": 9}), now=NOW + timedelta(days=5))
        self.assertEqual(counts["cooldown"], 1)
        self.add(make_post(4, "same"))
        counts = run_pipeline(self.db, self.profile, ScriptedProvider({"4": 9}), now=NOW + timedelta(days=40))
        self.assertEqual(counts["drafted"], 1)

    def test_invalid_draft_is_never_queued(self):
        bad = good_draft()
        bad["lines"][1]["text"] = "I shipped an eval harness with 900 tests."
        self.add(make_post(1))
        counts = run_pipeline(self.db, self.profile, ScriptedProvider({"1": 9}, [bad]), now=NOW)
        self.assertEqual((counts["drafted"], counts["draft_failed"]), (0, 1))
        self.assertEqual(store.stats(self.db), {"draft_failed": 1})

    def test_retry_can_recover_with_issues_fed_back(self):
        bad = good_draft()
        bad["lines"][1]["text"] = "I shipped an eval harness with 900 tests."
        self.add(make_post(1))
        provider = ScriptedProvider({"1": 9}, [bad, good_draft()])
        counts = run_pipeline(self.db, self.profile, provider, now=NOW)
        self.assertEqual(counts["drafted"], 1)

    def test_provider_outage_leaves_post_for_next_run(self):
        self.add(make_post(1))
        counts = run_pipeline(self.db, self.profile, ScriptedProvider({"1": 9}, fail_draft=True), now=NOW)
        self.assertEqual(counts["errors"], 1)
        self.assertEqual(store.stats(self.db), {"scored": 1})

    def test_refuses_todo_placeholders(self):
        data = profile_data()
        data["facts"][0]["text"] = "TODO: fill"
        with self.assertRaises(ProfileError):
            run_pipeline(self.db, parse_profile(data), OfflineProvider(), now=NOW)

    def test_offline_provider_end_to_end_passes_validator(self):
        self.add(make_post(1), make_post(2, "other", text="lunch was great today"))
        counts = run_pipeline(self.db, self.profile, OfflineProvider(), now=NOW)
        self.assertEqual(counts["drafted"], 1)
        self.assertIn("103 tests", store.by_status(self.db, "drafted")[0]["draft"])


class QueryTests(unittest.TestCase):
    def test_search_url_is_encoded_live_tab(self):
        url = search_url('("hiring") -filter:replies min_faves:5')
        self.assertTrue(url.startswith("https://x.com/search?q="))
        self.assertNotIn(" ", url)
        self.assertTrue(url.endswith("&f=live"))


if __name__ == "__main__":
    unittest.main()

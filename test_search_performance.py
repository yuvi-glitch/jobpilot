"""Offline regression tests for cached searches and strict resume filtering."""
import json
import time
import unittest
from unittest.mock import patch

import global_search
import job_connectors as feeds
import search_rules as rules
import sources
from test_global_search import job, query


def board(name="example"):
    return dict(id="board:gh:"+name, name=name, board=name, platform="greenhouse",
                method="api", connector="gh", enabled=True, countries=["*"], ttl=1800)


class SearchPerformance(unittest.TestCase):
    def setUp(self):
        self.store = {}
        self.reads = []
        self.partial = []
        self.boards = [board()]
        self.postings = [
            job(id="a", source_id="a", url="https://example.com/a", location="Chennai",
                body="SQL and Python. Visa sponsorship offered."),
            job(id="b", source_id="b", url="https://example.com/b", location="Berlin",
                body="NoSQL databases. No visa sponsorship."),
        ]
        self.start = int(time.time())
        self.start_patch("job_connectors.DECODED_FEEDS", feeds.FeedCache())
        self.start_patch("source_registry.registry", return_value=self.boards)
        self.fetch = self.start_patch("job_connectors.retrieve", return_value=(self.postings, []))

    def start_patch(self, *args, **kwargs):
        mock = patch(*args, **kwargs)
        self.addCleanup(mock.stop)
        return mock.start()

    def read(self, key, default):
        self.reads.append(key)
        return json.loads(self.store[key]) if key in self.store else default

    def write(self, key, value):
        self.store[key] = json.dumps(value)

    def search(self, profile=None, imports=None, **options):
        self.partial.clear()
        self.previews = []
        def preview(**state):
            self.partial[:] = state["items"]
            if self.partial:
                self.previews.append(list(self.partial))
        return global_search.search(
            query(**options), read=self.read, write=self.write, imports=imports or {}, sheets=0,
            progress=preview,
            profile=profile or {}, secrets={},
        )

    def test_cached_only_never_fetches_even_without_a_snapshot(self):
        with patch("job_connectors.httpx.Client") as client:
            imported = dict(self.postings[0], imported=self.start)
            result = self.search(cached_only=True, imports={"local":[imported]})
            self.assertEqual([j["id"] for j in result["jobs"]], ["a"])
            self.assertEqual(result["summary"]["attempted"], 0)
            self.assertEqual(result["coverage"][0]["status"], "skipped")
            self.assertNotIn("source-history", self.store)
            self.assertIsNone(global_search.exchange_rates(self.read, self.write, True, cached_only=True))
            self.fetch.assert_not_called()
            client.assert_not_called()

    def test_cached_only_labels_stale_and_excludes_expired_and_wrong_markets(self):
        self.boards[:] = [dict(board(), id="himalayas", connector="himalayas")]
        with patch("time.time", return_value=self.start):
            self.search(scope="india")
            self.assertFalse(self.search(cached_only=True, scope="countries", countries=["DE"])["jobs"])
            self.assertEqual(self.search(cached_only=True, scope="india")["summary"]["cached"], 1)
        history = self.store["source-history"]
        with patch("time.time", return_value=self.start+1800):
            result = self.search(cached_only=True, scope="india")
            self.assertEqual([j["freshness"] for j in result["jobs"]], ["stale cache"])
            self.assertEqual(result["summary"]["attempted"], 0)
            self.assertEqual(result["jobs"][0]["last_checked"], self.start)
        with patch("time.time", return_value=self.start+7200):
            self.assertFalse(self.search(cached_only=True, scope="india")["jobs"])
        self.assertEqual(self.store["source-history"], history)
        self.fetch.assert_called_once()

    def test_date_filter_requires_publication_and_merge_preserves_original_age(self):
        with patch("time.time", return_value=self.start):
            self.postings[0].update(date=self.start-60, date_kind="updated")
            self.postings[1].update(date=self.start+30, date_kind="posted")
            self.assertFalse(self.search(days=1)["jobs"])
            posted = dict(self.postings[0], date=self.start-120, date_kind="posted", imported=self.start)
            result = self.search(days=1, imports={"local":[posted]})
            self.assertEqual([j["date"] for j in result["jobs"]], [posted["date"]])
            self.assertEqual(result["jobs"][0]["date_kind"], "posted")
            posted.update(date=self.start-86401)
            self.assertFalse(self.search(days=1, imports={"local":[posted]})["jobs"])
            self.assertEqual(len(self.search()["jobs"]), 2)

    def test_first_match_published_before_finishing_large_batch(self):
        result = self.search()
        self.assertEqual([j["id"] for j in self.previews[0]], ["a"])
        self.assertEqual([j["id"] for j in self.partial], ["a", "b"])
        self.assertLessEqual(result["summary"]["first_match_ms"], result["summary"]["elapsed_ms"])
        self.assertIsNone(self.search(role="Accountant")["summary"]["first_match_ms"])

    def test_schedule_prioritizes_cached_feeds_and_interleaves_providers(self):
        self.search()
        rows = [board("first"), board("second"), board("third"), self.boards[0],
                dict(board("other"), connector="lever")]
        order = list(feeds.search_order(rows, query(), self.read, self.start+10))
        self.assertEqual([r["board"] for r in order], ["example","first","other","second","third"])

    def test_file_metadata_does_not_replace_search_preferences(self):
        self.write("profile", {"file":"CV.pdf", "revision":"test"})
        self.assertEqual(global_search.local_profile(self.read), global_search.SUGGESTED)
        self.write("profile", {"file":"CV.pdf", "city":"Chennai", "title":"Analyst"})
        self.assertEqual(global_search.local_profile(self.read)["roles"], ["Analyst"])

    def test_tls_store_is_loaded_once_only_for_live_requests(self):
        with patch("job_connectors._TLS_CONTEXT", None), patch("httpx.create_ssl_context") as create, \
                patch("httpx.Client") as client:
            with feeds.SearchClient():
                create.assert_not_called()
            for _ in range(2):
                with feeds.SearchClient() as session:
                    session.ready()
                    self.assertIs(session.ready(), client.return_value)
            create.assert_called_once_with()
            self.assertEqual(client.call_count, 2)
            self.assertIs(client.call_args.kwargs["verify"], create.return_value)
            self.assertFalse(client.call_args.kwargs["follow_redirects"])

    def test_bad_provider_row_does_not_prevent_matching_other_rows(self):
        invalid = dict(self.postings[0], locations=[{"label":"Example"}])
        listings, errors = feeds.normalize([invalid, *self.postings], lambda row: row)
        self.assertEqual(listings, self.postings)
        self.assertEqual(errors, 1)
        key = feeds.cache_key(self.boards[0], query())
        self.write(key, dict(stamp=self.start, jobs=[invalid], notes=[]))
        self.assertEqual(len(self.search()["jobs"]), 2)
        self.fetch.assert_called_once()

    def test_normalization_keeps_compensation_experience_and_unicode_terms(self):
        self.assertEqual(sources.experience("Need 3–6 years of experience or 7 yrs of coding."), [3,6])
        self.assertEqual(sources.money("Salary 15 to 20 LPA", location="Chennai"), ["INR",1500000,2000000])
        self.assertEqual(sources.money("USD 100k–120k", location="Berlin"), ["USD",100000,120000])
        self.assertEqual(sources.money("$100k–120k", location="Chennai"), [])
        self.assertEqual(sources.terms("C++ / C# SDE, front-end! "*10), {"c++","c#","software","engineer","frontend"})
        self.assertEqual(sources.terms("Ingénieur de données "*10), {"ingénieur","de","données"})
        pay = rules.advertised_compensation({"body":"Gehalt EUR 70000 per year"}, {"DE"})
        self.assertEqual(pay["amounts"], [70000])

    def test_warm_cache_skips_network_decoding_and_content_analysis(self):
        initial = self.search(profile={"skills":["SQL","Python"]})
        self.assertEqual(initial["jobs"][0]["matched_skills"], ["SQL", "Python"])
        self.reads.clear()
        with patch("job_connectors.httpx.Client") as client, patch("sources.evidence") as evidence, \
                patch("search_rules.eligibility") as eligibility:
            second = self.search(profile={"skills":["NoSQL"]}, location="Berlin")
            client.assert_not_called()
            evidence.assert_not_called()
            eligibility.assert_not_called()
        self.assertFalse(any(k.startswith("global-feed/") for k in self.reads))
        self.assertEqual(second["summary"]["cached"], 1)
        self.assertEqual([j["id"] for j in second["jobs"]], ["b"])
        self.assertEqual(second["jobs"][0]["matched_skills"], ["NoSQL"])
        self.assertEqual(self.search(role="Accountant")["jobs"], [])
        self.fetch.assert_called_once()

    def test_expired_feed_refreshes_same_id_and_corrupt_cache_recovers(self):
        with patch("time.time", return_value=self.start):
            self.search()
        self.fetch.return_value = ([dict(self.postings[0], body="No visa sponsorship.")], [])
        with patch("time.time", return_value=self.start+1801):
            updated = self.search()
            self.assertEqual(updated["jobs"][0]["eligibility"]["sponsorship"]["value"], "no")
        key = next(k for k in self.store if k.startswith("global-feed/"))
        self.store[key] = "{"
        with patch("time.time", return_value=self.start+3602):
            self.assertEqual(self.search()["summary"]["succeeded"], 1)
        self.assertEqual(self.fetch.call_count, 3)

    def test_role_matching_analyzes_each_text_once(self):
        listing = job(role="Platform Engineer", body="Work on ETL and SQL systems.")
        with patch("sources.terms", wraps=sources.terms) as tokenize:
            result = sources.evidence(listing, "SQL Developer, ETL Developer, BI Engineer")
        self.assertTrue(result[0])
        calls = [c for c in tokenize.call_args_list if c.args == (listing["body"],)]
        self.assertEqual(len(calls), 1)
        with patch("search_rules.match_score", wraps=rules.match_score) as score:
            self.search()
        self.assertEqual(score.call_count, len(self.postings))

    def test_resume_gate_includes_preview_coverage_dashboard_and_alerts(self):
        result = self.search(resume_only=True, resume_keywords=["SQL","Python"], resume_min=2)
        for rows in (*self.previews, result["jobs"]):
            self.assertEqual([j["id"] for j in rows], ["a"])
            self.assertEqual(rows[0]["resume_hits"], ["SQL","Python"])
            self.assertEqual(rows[0]["matched_skills"], rows[0]["resume_hits"])
            self.assertNotIn("_decision", rows[0])
        self.assertEqual(result["coverage"][0]["matched"], 1)
        self.assertEqual(result["coverage"][0]["unique"], 1)
        self.assertEqual(result["dashboard"]["country"], {"IN":1})
        self.assertEqual(result["rejected"]["resume"], 1)
        self.assertEqual(set(self.fetch.call_args.args[1]), {"role","location","scope","countries"})
        self.assertNotIn("resume_hits", next(v for k,v in self.store.items() if k.startswith("global-feed/")))
        state, _ = global_search.new_matches("search", result["jobs"], {}, self.start)
        updated = self.search(resume_only=True, resume_keywords=["NoSQL"], resume_min=1)
        _, notices = global_search.new_matches("search", updated["jobs"], state, self.start+1)
        self.assertEqual([n["id"] for n in notices], ["b"])
        self.assertEqual(self.search(resume_only=True, resume_keywords=[], resume_min=0)["jobs"], [])
        self.assertEqual(len(self.search()["jobs"]), 2)

    def test_merged_records_recheck_resume_and_leave_original_cache_intact(self):
        posting = dict(self.postings[0], imported=self.start, source="Portal", body="This new description is longer and contains NoSQL only.")
        result = self.search(imports={"local":[posting]}, resume_only=True, resume_keywords=["SQL"])
        self.assertFalse(result["jobs"])
        self.assertEqual(result["rejected"]["duplicate"], 1)
        fresh = self.search(resume_only=True, resume_keywords=["SQL"])
        self.assertEqual([j["id"] for j in fresh["jobs"]], ["a"])
        self.assertEqual(fresh["jobs"][0]["body"], self.postings[0]["body"])

    def test_smart_details_cache_follows_actual_local_roles(self):
        self.boards[:] = [dict(board(), id="board:sr:example", connector="sr", platform="smartrecruiters")]
        self.search(role="Data Engineer, Platform Engineer")
        self.search(role="Data Engineer, Platform Engineer", resume_only=True, resume_keywords=["SQL"])
        self.search(role="ETL Developer, Analytics Engineer")
        self.assertEqual(self.fetch.call_count, 2)

    def test_skill_cache_does_not_mix_preferences_resume_or_thresholds(self):
        with patch("resume_search.match_keywords", wraps=global_search.resume_search.match_keywords) as match:
            strict = dict(resume_only=True, resume_keywords=["Python","Kafka"])
            self.assertEqual([j["id"] for j in self.search(**strict)["jobs"]],["a"])
            self.assertFalse(self.search(**strict,resume_min=2)["jobs"])
            self.assertEqual(match.call_count,2)
            regular = self.search(profile={"skills":["Python","Kafka"]})
            self.assertEqual(len(regular["jobs"]),2)
            current = self.search(resume_only=True,resume_keywords=["NoSQL"])
            self.assertEqual([j["id"] for j in current["jobs"]],["b"])
            self.assertEqual(match.call_count,4)
            self.assertTrue(all("resume_hits" not in j for j in regular["jobs"]))

"""Unit & optional live-API tests for app-store-aso-reviews-intel."""

from __future__ import annotations

import os
import unittest

from src.engine import (
    analyze_review_sentiment,
    build_aso_keyword_report,
    build_version_sentiment_report,
    fetch_reviews,
    fetch_top_charts,
    lookup_apps,
    normalize_country,
    parse_app_identifier,
)


class TestAppStoreUnit(unittest.TestCase):
    def test_parse_app_identifier(self):
        self.assertEqual(parse_app_identifier("1232780281"), ("id", "1232780281"))
        self.assertEqual(
            parse_app_identifier("https://apps.apple.com/us/app/notion/id1232780281?uo=4"),
            ("id", "1232780281"),
        )
        self.assertEqual(
            parse_app_identifier("https://itunes.apple.com/lookup?id=389801252"),
            ("id", "389801252"),
        )
        self.assertEqual(parse_app_identifier("notion.id"), ("bundleId", "notion.id"))

    def test_normalize_country(self):
        self.assertEqual(normalize_country("UK"), "gb")
        self.assertEqual(normalize_country("JP"), "jp")
        self.assertEqual(normalize_country("bad_code"), "us")

    def test_sentiment_and_issue_tags(self):
        neg = analyze_review_sentiment(
            1,
            "Keeps crashing after update",
            "App freezes on login and the subscription is way too expensive!",
        )
        self.assertEqual(neg["sentimentLabel"], "negative")
        self.assertLess(neg["sentimentScore"], -0.5)
        self.assertIn("crash_bug", neg["issueCategories"])
        self.assertIn("login_account", neg["issueCategories"])
        self.assertIn("pricing_subscription", neg["issueCategories"])

        pos = analyze_review_sentiment(5, "Love it", "Fast, clean, and super intuitive.")
        self.assertEqual(pos["sentimentLabel"], "positive")
        self.assertIn("praise", pos["issueCategories"])

        zh = analyze_review_sentiment(1, "一直闪退", "更新后登录验证码收不到，广告太多")
        self.assertEqual(zh["sentimentLabel"], "negative")
        self.assertIn("crash_bug", zh["issueCategories"])
        self.assertIn("login_account", zh["issueCategories"])
        self.assertIn("ads", zh["issueCategories"])

    def test_version_regression_alert(self):
        reviews = []
        for i in range(6):
            reviews.append({
                "reviewId": f"new_{i}",
                "rating": 1,
                "version": "2.1.0",
                "title": "Crash",
                "content": "Broken after update",
                "updatedAt": f"2026-12-0{i+1}T00:00:00+00:00",
            })
            reviews.append({
                "reviewId": f"old_{i}",
                "rating": 5,
                "version": "2.0.9",
                "title": "Awesome",
                "content": "Smooth and reliable",
                "updatedAt": f"2026-11-0{i+1}T00:00:00+00:00",
            })
        rep = build_version_sentiment_report("123", "us", reviews, {"name": "DemoApp", "version": "2.1.0"})
        self.assertTrue(rep["regressionAlert"])
        self.assertEqual(rep["latestVersion"], "2.1.0")
        self.assertEqual(rep["latestVersionDeltaVsPrev"], -4.0)
        self.assertEqual(rep["topOverallComplaints"][0]["category"], "crash_bug")

    def test_only_new_truncation_saves_only_pushed_ids(self):
        import asyncio
        import logging
        from unittest.mock import patch
        from src.main import _run_core

        fake_reviews = [
            {"reviewId": "r1", "rating": 1},
            {"reviewId": "r3", "rating": 1},
            {"reviewId": "r4", "rating": 1},
        ]
        # r2 was a 5-star review filtered out between r1 and r3
        fake_fetched_ids = ["r1", "r2", "r3", "r4"]
        saved_state: dict[str, list[str]] = {}

        async def fake_emit(chunk, event_name):
            # Simulate budget cap allowing only 2 of 3 matching reviews (r1, r3)
            return 2, True

        async def noop_start():
            return True

        async def load_seen(key):
            return []

        async def save_seen(key, ids):
            saved_state[key] = ids

        with patch("src.main.fetch_reviews", return_value=(fake_reviews, fake_fetched_ids)):
            summary = asyncio.run(
                _run_core(
                    {"mode": "reviews", "apps": ["123"], "countries": ["us"], "onlyNew": True},
                    fake_emit,
                    noop_start,
                    load_seen,
                    save_seen,
                    logging.getLogger("test"),
                )
            )
        self.assertEqual(summary["emitted"], 2)
        self.assertTrue(summary["limitReached"])
        self.assertEqual(saved_state["seen_123_us"], ["r1", "r2", "r3"])
        self.assertNotIn("r4", saved_state["seen_123_us"])


@unittest.skipUnless(os.environ.get("RUN_LIVE_TESTS") == "1", "Set RUN_LIVE_TESTS=1 to hit Apple APIs")
class TestAppStoreLive(unittest.TestCase):
    def test_lookup_and_reviews(self):
        apps = lookup_apps(["1232780281"], country="us")
        self.assertEqual(len(apps), 1)
        self.assertEqual(apps[0]["appId"], "1232780281")
        self.assertTrue(apps[0]["name"])

        reviews, ids = fetch_reviews("1232780281", country="us", max_pages=1, max_items=10)
        self.assertEqual(len(reviews), 10)
        self.assertIn("sentimentLabel", reviews[0])
        self.assertGreaterEqual(len(ids), 10)

        rep = build_version_sentiment_report("1232780281", "us", reviews, apps[0])
        self.assertEqual(rep["reviewsAnalyzed"], 10)
        self.assertTrue(rep["versions"])

    def test_aso_keyword_report(self):
        rep = build_aso_keyword_report("notion", country="us", search_limit=15, track_app_ids=["1232780281"])
        self.assertGreater(rep["resultsScanned"], 0)
        self.assertIsInstance(rep["difficultyScore"], float)
        self.assertIsInstance(rep["opportunityScore"], float)
        self.assertTrue(rep["autocompleteHints"])
        self.assertIn("1232780281", rep["trackedAppRanks"])

    def test_top_charts(self):
        charts = fetch_top_charts(country="us", chart_type="top-free", limit=5, enrich=True)
        self.assertEqual(len(charts), 5)
        self.assertEqual(charts[0]["rank"], 1)
        self.assertIsNotNone(charts[0]["rating"])


if __name__ == "__main__":
    unittest.main()

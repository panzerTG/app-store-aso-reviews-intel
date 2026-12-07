"""Apify Actor entrypoint (with Pay-Per-Event charging & local CLI fallback)."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from .engine import (
    AppleStoreError,
    build_aso_keyword_report,
    build_version_sentiment_report,
    fetch_reviews,
    fetch_top_charts,
    lookup_apps,
    normalize_country,
    resolve_app_id,
    search_apps,
)

MAX_STORED_SEEN_IDS = 1500


async def _run_core(
    actor_input: dict[str, Any],
    emit,
    charge_start,
    load_seen,
    save_seen,
    logger: logging.Logger,
) -> dict[str, Any]:
    mode = str(actor_input.get("mode") or "reviews").strip().lower()
    raw_apps = [str(x).strip() for x in (actor_input.get("apps") or []) if str(x).strip()]
    keywords = [str(x).strip() for x in (actor_input.get("keywords") or []) if str(x).strip()]
    countries = [normalize_country(c) for c in (actor_input.get("countries") or ["us"]) if str(c).strip()]
    if not countries:
        countries = ["us"]
    # Deduplicate while preserving order
    countries = list(dict.fromkeys(countries))

    max_items = max(1, min(5000, int(actor_input.get("maxItems") or 200)))
    max_pages = max(1, min(10, int(actor_input.get("maxPages") or 2)))
    min_rating = max(1, min(5, int(actor_input.get("minRating") or 1)))
    max_rating = max(min_rating, min(5, int(actor_input.get("maxRating") or 5)))
    version_filter = actor_input.get("versionFilter") or None
    review_keyword = actor_input.get("reviewKeyword") or None
    since_date = actor_input.get("sinceDate") or None
    only_new = bool(actor_input.get("onlyNew", False))
    sort_reviews = str(actor_input.get("sortReviews") or "mostRecent")
    include_sentiment = bool(actor_input.get("includeSentiment", True))
    chart_type = str(actor_input.get("chartType") or "top-free")
    chart_limit = max(1, min(100, int(actor_input.get("chartLimit") or 25)))
    enrich_charts = bool(actor_input.get("enrichCharts", True))
    search_limit = max(1, min(200, int(actor_input.get("searchLimit") or 50)))
    include_hints = bool(actor_input.get("includeHints", True))

    if not await charge_start():
        logger.warning("Spending limit reached before run start.")
        return {"mode": mode, "emitted": 0, "limitReached": True}

    emitted = 0
    limit_reached = False
    errors: list[dict[str, str]] = []

    async def push_items(items: list[dict[str, Any]], event_name: str) -> bool:
        nonlocal emitted, limit_reached
        if not items or limit_reached or emitted >= max_items:
            return not limit_reached and emitted < max_items
        remaining = max_items - emitted
        chunk = items[:remaining]
        pushed, hit_limit = await emit(chunk, event_name)
        emitted += pushed
        if hit_limit:
            limit_reached = True
            logger.warning("Reached user maxTotalChargeUsd spending limit during '%s'.", event_name)
            return False
        return emitted < max_items

    if mode == "app_details":
        if not raw_apps:
            raise ValueError("'apps' is required for mode='app_details'.")
        for cc in countries:
            if emitted >= max_items or limit_reached:
                break
            try:
                records = await asyncio.to_thread(lookup_apps, raw_apps, cc)
                await push_items(records, "app-details")
            except AppleStoreError as exc:
                logger.warning("lookup_apps failed (%s): %s", cc, exc)
                errors.append({"country": cc, "error": str(exc)})

    elif mode == "reviews":
        if not raw_apps:
            raise ValueError("'apps' is required for mode='reviews'.")
        for raw_app in raw_apps:
            if emitted >= max_items or limit_reached:
                break
            for cc in countries:
                if emitted >= max_items or limit_reached:
                    break
                try:
                    app_id = await asyncio.to_thread(resolve_app_id, raw_app, cc)
                    state_key = f"seen_{app_id}_{cc}"
                    prev_seen = await load_seen(state_key) if only_new else []
                    seen_set = set(prev_seen) if prev_seen else None

                    reviews, fetched_ids = await asyncio.to_thread(
                        fetch_reviews,
                        app_id=app_id,
                        country=cc,
                        max_pages=max_pages,
                        sort_by=sort_reviews,
                        min_rating=min_rating,
                        max_rating=max_rating,
                        version_filter=version_filter,
                        review_keyword=review_keyword,
                        since_date=since_date,
                        seen_ids=seen_set,
                        include_sentiment=include_sentiment,
                        max_items=max_items - emitted,
                    )
                    emitted_before = emitted
                    if reviews:
                        await push_items(reviews, "review")
                    actual_pushed = emitted - emitted_before
                    if only_new and fetched_ids:
                        if limit_reached or actual_pushed < len(reviews):
                            if actual_pushed > 0:
                                last_id = reviews[actual_pushed - 1]["reviewId"]
                                try:
                                    cut = fetched_ids.index(last_id) + 1
                                    ids_to_save = fetched_ids[:cut]
                                except ValueError:
                                    ids_to_save = [r["reviewId"] for r in reviews[:actual_pushed]]
                            else:
                                ids_to_save = []
                        else:
                            ids_to_save = fetched_ids
                        if ids_to_save:
                            merged = list(dict.fromkeys(ids_to_save + prev_seen))[:MAX_STORED_SEEN_IDS]
                            await save_seen(state_key, merged)
                    logger.info("Fetched %d review(s) (pushed %d) for app=%s country=%s", len(reviews), actual_pushed, app_id, cc)
                except (AppleStoreError, ValueError) as exc:
                    logger.warning("reviews failed (app=%s, country=%s): %s", raw_app, cc, exc)
                    errors.append({"app": raw_app, "country": cc, "error": str(exc)})

    elif mode == "version_sentiment":
        if not raw_apps:
            raise ValueError("'apps' is required for mode='version_sentiment'.")
        for raw_app in raw_apps:
            if emitted >= max_items or limit_reached:
                break
            for cc in countries:
                if emitted >= max_items or limit_reached:
                    break
                try:
                    app_id = await asyncio.to_thread(resolve_app_id, raw_app, cc)
                    meta_list = await asyncio.to_thread(lookup_apps, [app_id], cc)
                    meta = meta_list[0] if meta_list else None
                    reviews, _ = await asyncio.to_thread(
                        fetch_reviews,
                        app_id=app_id,
                        country=cc,
                        max_pages=max_pages,
                        sort_by="mostRecent",
                        min_rating=1,
                        max_rating=5,
                        since_date=since_date,
                        include_sentiment=True,
                        max_items=500,
                    )
                    report = build_version_sentiment_report(app_id, cc, reviews, meta)
                    await push_items([report], "version-sentiment-report")
                    logger.info(
                        "Built version sentiment report app=%s country=%s (%d reviews, %d versions)",
                        app_id,
                        cc,
                        len(reviews),
                        len(report["versions"]),
                    )
                except (AppleStoreError, ValueError) as exc:
                    logger.warning("version_sentiment failed (app=%s, country=%s): %s", raw_app, cc, exc)
                    errors.append({"app": raw_app, "country": cc, "error": str(exc)})

    elif mode == "aso_keyword":
        if not keywords:
            raise ValueError("'keywords' is required for mode='aso_keyword'.")
        for cc in countries:
            if emitted >= max_items or limit_reached:
                break
            tracked_ids: list[str] = []
            for raw_app in raw_apps:
                try:
                    tracked_ids.append(await asyncio.to_thread(resolve_app_id, raw_app, cc))
                except (AppleStoreError, ValueError):
                    pass
            for kw in keywords:
                if emitted >= max_items or limit_reached:
                    break
                try:
                    report = await asyncio.to_thread(
                        build_aso_keyword_report,
                        keyword=kw,
                        country=cc,
                        search_limit=search_limit,
                        track_app_ids=tracked_ids or None,
                        include_hints=include_hints,
                    )
                    await push_items([report], "aso-keyword-report")
                    logger.info(
                        "ASO report kw='%s' country=%s diff=%.1f pop=%.1f opp=%.1f",
                        kw,
                        cc,
                        report["difficultyScore"],
                        report["popularityProxyScore"],
                        report["opportunityScore"],
                    )
                except AppleStoreError as exc:
                    logger.warning("aso_keyword failed (kw=%s, country=%s): %s", kw, cc, exc)
                    errors.append({"keyword": kw, "country": cc, "error": str(exc)})

    elif mode == "charts":
        for cc in countries:
            if emitted >= max_items or limit_reached:
                break
            try:
                items = await asyncio.to_thread(
                    fetch_top_charts,
                    country=cc,
                    chart_type=chart_type,
                    limit=chart_limit,
                    enrich=enrich_charts,
                )
                await push_items(items, "chart-item")
            except AppleStoreError as exc:
                logger.warning("charts failed (country=%s): %s", cc, exc)
                errors.append({"country": cc, "error": str(exc)})

    elif mode == "search":
        if not keywords:
            raise ValueError("'keywords' is required for mode='search'.")
        for cc in countries:
            if emitted >= max_items or limit_reached:
                break
            for kw in keywords:
                if emitted >= max_items or limit_reached:
                    break
                try:
                    items = await asyncio.to_thread(search_apps, kw, cc, search_limit)
                    await push_items(items, "search-item")
                except AppleStoreError as exc:
                    logger.warning("search failed (kw=%s, country=%s): %s", kw, cc, exc)
                    errors.append({"keyword": kw, "country": cc, "error": str(exc)})
    else:
        raise ValueError(
            f"Unsupported mode '{mode}'. Use one of: "
            "reviews, version_sentiment, app_details, aso_keyword, charts, search."
        )

    return {
        "mode": mode,
        "countries": countries,
        "emitted": emitted,
        "limitReached": limit_reached,
        "errorCount": len(errors),
        "errors": errors[:20],
    }


async def _run_apify() -> None:
    from apify import Actor  # type: ignore[import-not-found]

    async with Actor:
        actor_input = await Actor.get_input() or {}
        state_store_name = str(actor_input.get("stateStoreName") or "app-store-aso-delta-state").strip()
        kv_store = None
        if actor_input.get("onlyNew"):
            kv_store = await Actor.open_key_value_store(name=state_store_name)

        async def charge_start() -> bool:
            # Startup fee is billed natively by Apify via synthetic `apify-actor-start`.
            return True

        async def emit(chunk: list[dict[str, Any]], event_name: str) -> tuple[int, bool]:
            try:
                res = await Actor.charge(event_name=event_name, count=len(chunk))
            except Exception as exc:
                if Actor.is_at_home():
                    Actor.log.error("Charging failed for event '%s' (%d items): %s", event_name, len(chunk), exc)
                    raise RuntimeError(f"Billing charge failed for event '{event_name}': {exc}") from exc
                Actor.log.debug("Charge '%s' skipped in local mode: %s", event_name, exc)
                if chunk:
                    await Actor.push_data(chunk)
                return len(chunk), False

            hit_limit = bool(getattr(res, "event_charge_limit_reached", False))
            charged = getattr(res, "charged_count", None)
            if isinstance(charged, int):
                if hit_limit and 0 <= charged < len(chunk):
                    chunk = chunk[:charged]
                elif 0 < charged < len(chunk):
                    chunk = chunk[:charged]
                    hit_limit = True

            if chunk:
                await Actor.push_data(chunk)
            return len(chunk), hit_limit

        async def load_seen(key: str) -> list[str]:
            if kv_store is None:
                return []
            val = await kv_store.get_value(key)
            return val if isinstance(val, list) else []

        async def save_seen(key: str, ids: list[str]) -> None:
            if kv_store is not None:
                await kv_store.set_value(key, ids)

        summary = await _run_core(actor_input, emit, charge_start, load_seen, save_seen, Actor.log)
        await Actor.set_value("SUMMARY", summary)
        Actor.log.info("Finished mode=%s emitted=%d errors=%d", summary["mode"], summary["emitted"], summary["errorCount"])


async def _run_local_cli(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(description="App Store ASO, Reviews & Sentiment Intel (local CLI)")
    parser.add_argument("--input", "-i", help="Path to JSON input file (or inline JSON string)")
    parser.add_argument("--output", "-o", help="Optional path to write JSON output array")
    parser.add_argument("--state-dir", default=".local_state", help="Local folder for onlyNew state files")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logger = logging.getLogger("app-store-intel")

    if args.input:
        p = Path(args.input)
        actor_input = json.loads(p.read_text(encoding="utf-8")) if p.exists() else json.loads(args.input)
    else:
        actor_input = {"mode": "app_details", "apps": ["1232780281"], "countries": ["us"]}

    collected: list[dict[str, Any]] = []
    state_root = Path(args.state_dir)

    async def charge_start() -> bool:
        return True

    async def emit(chunk: list[dict[str, Any]], event_name: str) -> tuple[int, bool]:
        collected.extend(chunk)
        return len(chunk), False

    async def load_seen(key: str) -> list[str]:
        f = state_root / f"{key}.json"
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
        return []

    async def save_seen(key: str, ids: list[str]) -> None:
        state_root.mkdir(parents=True, exist_ok=True)
        (state_root / f"{key}.json").write_text(json.dumps(ids), encoding="utf-8")

    summary = await _run_core(actor_input, emit, charge_start, load_seen, save_seen, logger)
    if args.output:
        Path(args.output).write_text(json.dumps(collected, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({"summary": summary, "items": collected}, ensure_ascii=False, indent=2))


async def main() -> None:
    if os.environ.get("APIFY_IS_AT_HOME") or os.environ.get("APIFY_LOCAL_STORAGE_DIR"):
        await _run_apify()
        return
    try:
        import apify  # noqa: F401  # type: ignore[import-not-found]
    except ImportError:
        await _run_local_cli(sys.argv[1:])
        return
    if len(sys.argv) > 1:
        await _run_local_cli(sys.argv[1:])
    else:
        await _run_apify()

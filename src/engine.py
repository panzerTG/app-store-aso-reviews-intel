"""Core Apple App Store ASO, Reviews, Charts & Version Sentiment engine.

Uses only Python 3.12 stdlib HTTP/XML/JSON libraries so cold starts stay <1s
and memory usage stays inside a 128 MB container. All endpoints are official,
public Apple App Store / iTunes APIs requiring no authentication or proxy.
"""

from __future__ import annotations

import json
import math
import plistlib
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Official Apple X-Apple-Store-Front numeric storefront IDs for accurate localized hints.
STOREFRONT_IDS: dict[str, str] = {
    "us": "143441-1,29",
    "gb": "143444-2,29",
    "uk": "143444-2,29",
    "ca": "143455-6,29",
    "au": "143460-27,29",
    "cn": "143465-19,29",
    "jp": "143462-9,29",
    "kr": "143466-13,29",
    "de": "143443-4,29",
    "fr": "143442-3,29",
    "es": "143454-5,29",
    "it": "143450-7,29",
    "nl": "143452-10,29",
    "se": "143456-12,29",
    "ch": "143459-4,29",
    "br": "143503-15,29",
    "mx": "143468-5,29",
    "in": "143467-1,29",
    "sg": "143464-1,29",
    "hk": "143463-19,29",
    "tw": "143470-18,29",
    "id": "143476-1,29",
    "th": "143475-1,29",
    "vn": "143471-1,29",
    "ph": "143474-1,29",
    "my": "143473-1,29",
    "pl": "143478-1,29",
    "tr": "143480-1,29",
    "sa": "143479-1,29",
    "ae": "143481-1,29",
    "ru": "143469-16,29",
    "at": "143445-4,29",
    "be": "143446-3,29",
    "dk": "143458-1,29",
    "fi": "143447-1,29",
    "no": "143457-1,29",
    "ie": "143449-2,29",
    "nz": "143461-27,29",
    "pt": "143453-15,29",
    "cz": "143489-1,29",
    "il": "143491-1,29",
    "za": "143472-1,29",
    "ar": "143505-5,29",
    "cl": "143483-5,29",
    "co": "143501-5,29",
    "ua": "143492-1,29",
}

ISSUE_PATTERNS: dict[str, tuple[str, ...]] = {
    "crash_bug": (
        "crash", "crashes", "crashing", "freeze", "freezes", "frozen", "bug", "bugs",
        "glitch", "glitchy", "broken", "error", "won't open", "blank screen", "stuck",
        "unusable", "force close", "闪退", "崩溃", "卡死", "报错", "打不开",
    ),
    "pricing_subscription": (
        "price", "pricing", "expensive", "paywall", "subscription", "subscribe", "charged",
        "refund", "billing", "cancel", "greedy", "overpriced", "free trial", "scam",
        "收费", "订阅", "太贵", "扣费", "退款", "会员",
    ),
    "ads": (
        "ads", "advert", "advertisement", "ad-free", "pop-up", "popup", "commercial",
        "spam", "广告", "弹窗",
    ),
    "performance_battery": (
        "slow", "lag", "laggy", "sluggish", "battery", "drain", "overheat", "hot",
        "loading", "takes forever", "heavy", "memory", "卡顿", "耗电", "发烫", "加载慢",
    ),
    "login_account": (
        "login", "log in", "sign in", "signin", "password", "verification", "otp",
        "locked out", "banned", "suspended", "account", "logout", "logged out",
        "登录", "验证码", "账号", "封号",
    ),
    "sync_data": (
        "sync", "syncing", "lost data", "deleted", "missing notes", "missing files",
        "disappeared", "offline", "backup", "cloud", "同步", "丢失", "离线",
    ),
    "ui_ux": (
        "confusing", "cluttered", "ugly", "redesign", "update ruined", "layout",
        "hard to use", "navigation", "dark mode", "font", "widget", "界面", "难用", "改版",
    ),
    "support": (
        "support", "customer service", "no reply", "no response", "unhelpful",
        "ticket", "客服", "没人管",
    ),
    "missing_feature": (
        "wish", "please add", "would be great", "missing", "feature request", "need a",
        "doesn't support", "no option", "希望增加", "缺少", "建议",
    ),
}

POSITIVE_WORDS = {
    "love", "great", "awesome", "amazing", "best", "excellent", "perfect", "helpful",
    "clean", "fast", "smooth", "intuitive", "fantastic", "wonderful", "solid",
    "reliable", "useful", "recommend", "favorite", "brilliant", "super", "easy",
    "好用", "推荐", "喜欢", "很棒", "流畅", "简洁", "神器", "不错",
}
NEGATIVE_WORDS = {
    "hate", "terrible", "horrible", "awful", "worst", "bad", "broken", "trash",
    "garbage", "useless", "annoying", "frustrating", "disappointed", "disappointing",
    "glitchy", "buggy", "crash", "crashes", "slow", "laggy", "scam", "greedy",
    "ruined", "unusable", "waste", "poor", "sucks", "pathetic", "nightmare",
    "垃圾", "难用", "闪退", "太差", "失望", "卡顿", "恶心", "骗钱", "崩溃",
}


class AppleStoreError(RuntimeError):
    """Raised when an Apple endpoint fails after retries."""


def _http_get(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
    retries: int = 3,
    backoff: float = 0.8,
) -> bytes:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if headers:
        req_headers.update(headers)

    last_err: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(backoff * (2**attempt))
                continue
            raise AppleStoreError(f"HTTP {exc.code} for {url}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_err = exc
            if attempt < retries - 1:
                time.sleep(backoff * (2**attempt))
                continue
            raise AppleStoreError(f"Network error for {url}: {exc}") from exc
    raise AppleStoreError(f"Failed to fetch {url}: {last_err}")


def normalize_country(code: str) -> str:
    c = (code or "us").strip().lower()
    if c == "uk":
        return "gb"
    if len(c) != 2 or not c.isalpha():
        return "us"
    return c


def parse_app_identifier(raw: str) -> tuple[str, str]:
    """Return ('id', numeric_id) or ('bundleId', bundle_id) from URL, ID, or bundle."""
    val = str(raw).strip()
    if not val:
        raise ValueError("Empty app identifier")
    if val.isdigit():
        return ("id", val)
    m = re.search(r"/id(\d+)", val)
    if m:
        return ("id", m.group(1))
    m_param = re.search(r"[?&]id=(\d+)", val)
    if m_param:
        return ("id", m_param.group(1))
    return ("bundleId", val)


def parse_iso_datetime(val: str | None) -> datetime | None:
    if not val:
        return None
    text = val.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def analyze_review_sentiment(rating: int, title: str, content: str) -> dict[str, Any]:
    """Deterministic, zero-LLM sentiment and complaint-category classifier."""
    combined = f"{title} {content}".lower()
    tokens = set(re.findall(r"[a-z0-9']+|[\u4e00-\u9fff]{2,}", combined))

    pos_hits = sum(1 for w in POSITIVE_WORDS if (w in tokens if w.isascii() else w in combined))
    neg_hits = sum(1 for w in NEGATIVE_WORDS if (w in tokens if w.isascii() else w in combined))

    # Blend star rating (dominant signal) with lexical balance -> [-1.0, 1.0].
    rating_component = (max(1, min(5, rating)) - 3) / 2.0
    lex_total = pos_hits + neg_hits
    lex_component = (pos_hits - neg_hits) / lex_total if lex_total > 0 else 0.0
    score = round(max(-1.0, min(1.0, 0.72 * rating_component + 0.28 * lex_component)), 3)

    if score >= 0.25:
        label = "positive"
    elif score <= -0.25:
        label = "negative"
    else:
        label = "neutral"

    issues: list[str] = []
    for cat, needles in ISSUE_PATTERNS.items():
        for needle in needles:
            if needle.isascii():
                if " " in needle or "-" in needle or "'" in needle:
                    if needle in combined:
                        issues.append(cat)
                        break
                elif re.search(rf"\b{re.escape(needle)}\b", combined):
                    issues.append(cat)
                    break
            elif needle in combined:
                issues.append(cat)
                break

    if not issues and rating >= 4 and label == "positive":
        issues.append("praise")

    return {
        "sentimentLabel": label,
        "sentimentScore": score,
        "issueCategories": issues,
    }


def _normalize_app_record(raw: dict[str, Any], country: str) -> dict[str, Any]:
    size_bytes = int(raw.get("fileSizeBytes") or 0)
    return {
        "recordType": "app_details",
        "appId": str(raw.get("trackId", "")),
        "bundleId": raw.get("bundleId"),
        "country": country,
        "name": raw.get("trackName"),
        "developer": raw.get("artistName"),
        "developerId": str(raw.get("artistId", "")) if raw.get("artistId") is not None else None,
        "price": raw.get("price", 0.0),
        "currency": raw.get("currency"),
        "formattedPrice": raw.get("formattedPrice"),
        "isFree": (raw.get("price") or 0) == 0,
        "version": raw.get("version"),
        "releaseDate": raw.get("releaseDate"),
        "currentVersionReleaseDate": raw.get("currentVersionReleaseDate"),
        "releaseNotes": raw.get("releaseNotes"),
        "rating": round(float(raw["averageUserRating"]), 3) if raw.get("averageUserRating") is not None else None,
        "ratingCount": int(raw.get("userRatingCount") or 0),
        "currentVersionRating": (
            round(float(raw["averageUserRatingForCurrentVersion"]), 3)
            if raw.get("averageUserRatingForCurrentVersion") is not None
            else None
        ),
        "currentVersionRatingCount": int(raw.get("userRatingCountForCurrentVersion") or 0),
        "primaryGenre": raw.get("primaryGenreName"),
        "genres": raw.get("genres") or [],
        "contentRating": raw.get("contentAdvisoryRating"),
        "fileSizeMb": round(size_bytes / (1024 * 1024), 2) if size_bytes else None,
        "minimumOsVersion": raw.get("minimumOsVersion"),
        "languages": raw.get("languageCodesISO2A") or [],
        "iconUrl": raw.get("artworkUrl512") or raw.get("artworkUrl100"),
        "screenshotCount": len(raw.get("screenshotUrls") or []),
        "screenshotUrls": raw.get("screenshotUrls") or [],
        "sellerUrl": raw.get("sellerUrl"),
        "storeUrl": raw.get("trackViewUrl"),
        "description": raw.get("description"),
        "fetchedAt": datetime.now(timezone.utc).isoformat(),
    }


def lookup_apps(identifiers: list[str], country: str = "us") -> list[dict[str, Any]]:
    """Batch-lookup apps by numeric IDs and/or bundle IDs for one storefront."""
    cc = normalize_country(country)
    ids: list[str] = []
    bundles: list[str] = []
    for raw in identifiers:
        kind, val = parse_app_identifier(raw)
        if kind == "id" and val not in ids:
            ids.append(val)
        elif kind == "bundleId" and val not in bundles:
            bundles.append(val)

    results: list[dict[str, Any]] = []
    seen: set[str] = set()

    for param_name, values in (("id", ids), ("bundleId", bundles)):
        for i in range(0, len(values), 100):
            batch = values[i : i + 100]
            qs = urllib.parse.urlencode({param_name: ",".join(batch), "country": cc})
            url = f"https://itunes.apple.com/lookup?{qs}"
            payload = json.loads(_http_get(url).decode("utf-8"))
            for item in payload.get("results") or []:
                if item.get("wrapperType") not in (None, "software") and item.get("kind") != "software":
                    continue
                rec = _normalize_app_record(item, cc)
                if rec["appId"] and rec["appId"] not in seen:
                    seen.add(rec["appId"])
                    results.append(rec)
    return results


def resolve_app_id(identifier: str, country: str = "us") -> str:
    kind, val = parse_app_identifier(identifier)
    if kind == "id":
        return val
    found = lookup_apps([val], country=country)
    if not found:
        raise AppleStoreError(f"Could not resolve bundleId '{val}' in storefront '{country}'")
    return found[0]["appId"]


def fetch_reviews(
    app_id: str,
    country: str = "us",
    max_pages: int = 2,
    sort_by: str = "mostRecent",
    min_rating: int = 1,
    max_rating: int = 5,
    version_filter: str | None = None,
    review_keyword: str | None = None,
    since_date: str | None = None,
    seen_ids: set[str] | None = None,
    include_sentiment: bool = True,
    max_items: int | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Fetch filtered reviews for one app/country and return (reviews, all_fetched_ids)."""
    cc = normalize_country(country)
    sort_param = sort_by if sort_by in ("mostRecent", "mostHelpful") else "mostRecent"
    pages = max(1, min(10, int(max_pages)))
    since_dt = parse_iso_datetime(since_date)
    kw_lower = (review_keyword or "").strip().lower()
    ver_filter = (version_filter or "").strip()

    collected: list[dict[str, Any]] = []
    all_seen: list[str] = []
    local_ids: set[str] = set()

    for page in range(1, pages + 1):
        url = (
            f"https://itunes.apple.com/{cc}/rss/customerreviews/"
            f"page={page}/id={app_id}/sortBy={sort_param}/json"
        )
        try:
            raw = _http_get(url)
        except AppleStoreError:
            if page == 1:
                raise
            break

        payload = json.loads(raw.decode("utf-8"))
        entries = (payload.get("feed") or {}).get("entry") or []
        if isinstance(entries, dict):
            entries = [entries]
        if not entries:
            break

        stop_paging = False
        for entry in entries:
            # Occasionally page 1 includes app metadata entry without im:rating
            if "im:rating" not in entry:
                continue
            review_id = str((entry.get("id") or {}).get("label") or "")
            if not review_id or review_id in local_ids:
                continue
            local_ids.add(review_id)
            all_seen.append(review_id)

            if seen_ids and review_id in seen_ids:
                if sort_param == "mostRecent":
                    stop_paging = True
                    break
                continue

            updated_str = (entry.get("updated") or {}).get("label")
            updated_dt = parse_iso_datetime(updated_str)
            if since_dt and updated_dt and updated_dt < since_dt:
                if sort_param == "mostRecent":
                    stop_paging = True
                    break
                continue

            try:
                rating = int((entry.get("im:rating") or {}).get("label") or 0)
            except ValueError:
                continue
            if rating < min_rating or rating > max_rating:
                continue

            version = str((entry.get("im:version") or {}).get("label") or "")
            if ver_filter and not version.startswith(ver_filter):
                continue

            title = str((entry.get("title") or {}).get("label") or "")
            body = str((entry.get("content") or {}).get("label") or "")
            if kw_lower and kw_lower not in title.lower() and kw_lower not in body.lower():
                continue

            author_obj = entry.get("author") or {}
            author_name = (author_obj.get("name") or {}).get("label")
            link_obj = entry.get("link") or {}
            review_url = (link_obj.get("attributes") or {}).get("href") if isinstance(link_obj, dict) else None

            rec: dict[str, Any] = {
                "recordType": "review",
                "reviewId": review_id,
                "appId": str(app_id),
                "country": cc,
                "rating": rating,
                "version": version,
                "title": title,
                "content": body,
                "author": author_name,
                "updatedAt": updated_str,
                "voteCount": int((entry.get("im:voteCount") or {}).get("label") or 0),
                "voteSum": int((entry.get("im:voteSum") or {}).get("label") or 0),
                "reviewUrl": review_url,
                "fetchedAt": datetime.now(timezone.utc).isoformat(),
            }
            if include_sentiment:
                rec.update(analyze_review_sentiment(rating, title, body))

            collected.append(rec)
            if max_items is not None and len(collected) >= max_items:
                return collected, all_seen

        if stop_paging:
            break

    return collected, all_seen


def _version_sort_key(ver: str) -> tuple[Any, ...]:
    parts = re.findall(r"\d+|[a-zA-Z]+", ver or "")
    if not parts:
        return (0,)
    return tuple((1, int(p)) if p.isdigit() else (0, p.lower()) for p in parts)


def build_version_sentiment_report(
    app_id: str,
    country: str,
    reviews: list[dict[str, Any]],
    app_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Summarize review sentiment & complaint regressions grouped by app version."""
    cc = normalize_country(country)
    by_ver: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in reviews:
        by_ver[r.get("version") or "unknown"].append(r)

    sorted_versions = sorted(by_ver.keys(), key=_version_sort_key, reverse=True)
    version_rows: list[dict[str, Any]] = []
    overall_issues: Counter[str] = Counter()

    for ver in sorted_versions:
        grp = by_ver[ver]
        count = len(grp)
        ratings = [int(x["rating"]) for x in grp]
        avg_r = round(sum(ratings) / count, 3) if count else 0.0
        dist = {str(s): sum(1 for r in ratings if r == s) for s in range(1, 6)}
        sentiments = [x.get("sentimentLabel") or analyze_review_sentiment(x["rating"], x.get("title", ""), x.get("content", ""))["sentimentLabel"] for x in grp]
        pos_pct = round(100.0 * sum(1 for s in sentiments if s == "positive") / count, 1)
        neg_pct = round(100.0 * sum(1 for s in sentiments if s == "negative") / count, 1)

        issue_cnt: Counter[str] = Counter()
        for x in grp:
            cats = x.get("issueCategories")
            if cats is None:
                cats = analyze_review_sentiment(x["rating"], x.get("title", ""), x.get("content", ""))["issueCategories"]
            for c in cats:
                if c != "praise":
                    issue_cnt[c] += 1
                    overall_issues[c] += 1

        neg_samples = [
            f"[{x['rating']}*] {x.get('title', '').strip()}"
            for x in grp
            if int(x["rating"]) <= 2 and x.get("title")
        ][:3]
        pos_samples = [
            f"[{x['rating']}*] {x.get('title', '').strip()}"
            for x in grp
            if int(x["rating"]) >= 4 and x.get("title")
        ][:2]

        dates = [x.get("updatedAt") for x in grp if x.get("updatedAt")]
        version_rows.append({
            "version": ver,
            "reviewCount": count,
            "avgRating": avg_r,
            "ratingDistribution": dist,
            "positivePct": pos_pct,
            "negativePct": neg_pct,
            "topComplaints": [{"category": k, "count": v} for k, v in issue_cnt.most_common(5)],
            "firstReviewAt": min(dates) if dates else None,
            "lastReviewAt": max(dates) if dates else None,
            "sampleNegativeTitles": neg_samples,
            "samplePositiveTitles": pos_samples,
        })

    # Compute rating delta against immediately previous version.
    regression_alert = False
    latest_delta: float | None = None
    for idx, row in enumerate(version_rows):
        if idx + 1 < len(version_rows):
            prev = version_rows[idx + 1]
            delta = round(row["avgRating"] - prev["avgRating"], 3)
            row["avgRatingDeltaVsPrev"] = delta
            if idx == 0:
                latest_delta = delta
                if row["reviewCount"] >= 5 and prev["reviewCount"] >= 5 and delta <= -0.5:
                    regression_alert = True
        else:
            row["avgRatingDeltaVsPrev"] = None

    total = len(reviews)
    overall_avg = round(sum(int(r["rating"]) for r in reviews) / total, 3) if total else None

    return {
        "recordType": "version_sentiment_report",
        "appId": str(app_id),
        "appName": (app_meta or {}).get("name"),
        "currentStoreVersion": (app_meta or {}).get("version"),
        "storeOverallRating": (app_meta or {}).get("rating"),
        "storeRatingCount": (app_meta or {}).get("ratingCount"),
        "country": cc,
        "reviewsAnalyzed": total,
        "sampledAvgRating": overall_avg,
        "latestVersion": version_rows[0]["version"] if version_rows else None,
        "latestVersionAvgRating": version_rows[0]["avgRating"] if version_rows else None,
        "latestVersionDeltaVsPrev": latest_delta,
        "regressionAlert": regression_alert,
        "topOverallComplaints": [{"category": k, "count": v} for k, v in overall_issues.most_common(6)],
        "versions": version_rows[:12],
        "generatedAt": datetime.now(timezone.utc).isoformat(),
    }


def search_apps(keyword: str, country: str = "us", limit: int = 50) -> list[dict[str, Any]]:
    """Search iTunes App Store apps for a keyword in a storefront."""
    cc = normalize_country(country)
    lim = max(1, min(200, int(limit)))
    qs = urllib.parse.urlencode({
        "term": keyword,
        "country": cc,
        "entity": "software",
        "limit": lim,
    })
    url = f"https://itunes.apple.com/search?{qs}"
    payload = json.loads(_http_get(url).decode("utf-8"))
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(payload.get("results") or [], start=1):
        rec = _normalize_app_record(item, cc)
        rec["recordType"] = "search_item"
        rec["keyword"] = keyword
        rec["rank"] = idx
        out.append(rec)
    return out


def fetch_search_hints(keyword: str, country: str = "us") -> list[dict[str, Any]]:
    """Fetch official Apple App Store autocomplete hints ordered by Apple priority."""
    cc = normalize_country(country)
    sf = STOREFRONT_IDS.get(cc, STOREFRONT_IDS["us"])
    qs = urllib.parse.urlencode({"clientApplication": "Software", "term": keyword})
    url = f"https://search.itunes.apple.com/WebObjects/MZSearchHints.woa/wa/hints?{qs}"
    raw = _http_get(url, headers={"X-Apple-Store-Front": sf})
    plist_data = plistlib.loads(raw)
    hints: list[dict[str, Any]] = []
    for idx, h in enumerate(plist_data.get("hints") or [], start=1):
        term = h.get("term")
        if term:
            hints.append({
                "position": idx,
                "term": term,
                "priority": h.get("priority"),
            })
    return hints


def build_aso_keyword_report(
    keyword: str,
    country: str = "us",
    search_limit: int = 50,
    track_app_ids: list[str] | None = None,
    include_hints: bool = True,
) -> dict[str, Any]:
    """Compute ASO keyword ranks, autocomplete hints, difficulty & opportunity scores."""
    cc = normalize_country(country)
    results = search_apps(keyword, country=cc, limit=search_limit)
    hints: list[dict[str, Any]] = []
    if include_hints:
        try:
            hints = fetch_search_hints(keyword, country=cc)
        except Exception:
            hints = []

    kw_lower = keyword.strip().lower()
    kw_tokens = set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", kw_lower))
    top10 = results[:10]

    # Exact / partial title keyword saturation inside top 10.
    exact_matches = sum(1 for a in top10 if kw_lower in (a.get("name") or "").lower())
    avg_rating_count = (
        sum(a.get("ratingCount") or 0 for a in top10) / len(top10) if top10 else 0.0
    )
    median_rating_count = (
        sorted(a.get("ratingCount") or 0 for a in top10)[len(top10) // 2] if top10 else 0
    )
    avg_rating = (
        sum((a.get("rating") or 0.0) for a in top10 if a.get("rating")) / max(1, sum(1 for a in top10 if a.get("rating")))
        if top10
        else 0.0
    )
    giants_count = sum(1 for a in top10 if (a.get("ratingCount") or 0) >= 50_000)

    # Difficulty score (0-100): log review mass + title match saturation + quality + giants.
    mass_score = min(45.0, math.log10(max(1.0, avg_rating_count)) * 8.2)
    title_score = (exact_matches / max(1, len(top10))) * 25.0
    quality_score = max(0.0, (avg_rating - 3.0) / 2.0) * 15.0
    giant_score = min(15.0, giants_count * 3.0)
    difficulty = round(min(100.0, mass_score + title_score + quality_score + giant_score), 1)

    # Popularity proxy (0-100): exact autocomplete hit + hint volume + result depth + demand mass.
    hint_terms = [h["term"].lower() for h in hints]
    exact_hint_pos = next((i + 1 for i, t in enumerate(hint_terms) if t == kw_lower), None)
    prefix_hint_hits = sum(1 for t in hint_terms if kw_lower in t or (kw_tokens and kw_tokens.issubset(set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", t)))))
    hint_score = 35.0 if exact_hint_pos == 1 else (28.0 if exact_hint_pos and exact_hint_pos <= 3 else (20.0 if exact_hint_pos else min(18.0, prefix_hint_hits * 2.5)))
    hint_volume_score = min(20.0, len(hints) * 2.0)
    depth_score = min(20.0, (len(results) / max(1, min(search_limit, 50))) * 20.0)
    demand_score = min(25.0, math.log10(max(1.0, median_rating_count + 1)) * 5.0)
    popularity_proxy = round(min(100.0, hint_score + hint_volume_score + depth_score + demand_score), 1)

    # Opportunity favors higher popularity with manageable difficulty.
    opportunity = round(max(0.0, min(100.0, popularity_proxy * (1.0 - 0.62 * (difficulty / 100.0)))), 1)

    tracked_ranks: dict[str, int | None] = {}
    if track_app_ids:
        id_to_rank = {a["appId"]: a["rank"] for a in results}
        for tid in track_app_ids:
            tracked_ranks[str(tid)] = id_to_rank.get(str(tid))

    paid_in_top10 = sum(1 for a in top10 if not a.get("isFree"))

    return {
        "recordType": "aso_keyword_report",
        "keyword": keyword,
        "country": cc,
        "resultsScanned": len(results),
        "difficultyScore": difficulty,
        "popularityProxyScore": popularity_proxy,
        "opportunityScore": opportunity,
        "exactTitleMatchesTop10": exact_matches,
        "giantsOver50kRatingsTop10": giants_count,
        "paidAppsTop10": paid_in_top10,
        "avgRatingTop10": round(avg_rating, 3) if top10 else None,
        "avgRatingCountTop10": round(avg_rating_count, 1),
        "medianRatingCountTop10": median_rating_count,
        "exactAutocompletePosition": exact_hint_pos,
        "autocompleteHints": hints,
        "trackedAppRanks": tracked_ranks,
        "top10Apps": [
            {
                "rank": a["rank"],
                "appId": a["appId"],
                "bundleId": a["bundleId"],
                "name": a["name"],
                "developer": a["developer"],
                "rating": a["rating"],
                "ratingCount": a["ratingCount"],
                "price": a["formattedPrice"],
                "primaryGenre": a["primaryGenre"],
                "version": a["version"],
            }
            for a in top10
        ],
        "generatedAt": datetime.now(timezone.utc).isoformat(),
    }


def fetch_top_charts(
    country: str = "us",
    chart_type: str = "top-free",
    limit: int = 25,
    enrich: bool = True,
) -> list[dict[str, Any]]:
    """Fetch official Apple Marketing Tools top-free or top-paid App Store charts."""
    cc = normalize_country(country)
    ctype = chart_type if chart_type in ("top-free", "top-paid") else "top-free"
    lim = max(1, min(100, int(limit)))
    url = f"https://rss.applemarketingtools.com/api/v2/{cc}/apps/{ctype}/{lim}/apps.json"
    payload = json.loads(_http_get(url).decode("utf-8"))
    feed = payload.get("feed") or {}
    raw_items = feed.get("results") or []

    enriched_map: dict[str, dict[str, Any]] = {}
    if enrich and raw_items:
        ids = [str(x.get("id")) for x in raw_items if x.get("id")]
        try:
            for meta in lookup_apps(ids, country=cc):
                enriched_map[meta["appId"]] = meta
        except Exception:
            enriched_map = {}

    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items, start=1):
        aid = str(item.get("id", ""))
        meta = enriched_map.get(aid, {})
        out.append({
            "recordType": "chart_item",
            "chartType": ctype,
            "country": cc,
            "rank": idx,
            "appId": aid,
            "bundleId": meta.get("bundleId"),
            "name": item.get("name"),
            "developer": item.get("artistName"),
            "releaseDate": item.get("releaseDate"),
            "genres": [g.get("name") for g in (item.get("genres") or []) if g.get("name")],
            "rating": meta.get("rating"),
            "ratingCount": meta.get("ratingCount"),
            "version": meta.get("version"),
            "price": meta.get("price"),
            "formattedPrice": meta.get("formattedPrice"),
            "iconUrl": item.get("artworkUrl100"),
            "storeUrl": item.get("url"),
            "chartUpdatedAt": feed.get("updated"),
            "fetchedAt": datetime.now(timezone.utc).isoformat(),
        })
    return out

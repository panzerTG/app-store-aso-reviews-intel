# App Store ASO, Reviews & Version Sentiment Intelligence

All-in-one, proxy-free Apple App Store intelligence Actor & **MCP tool** powered exclusively by official public Apple iTunes / App Store endpoints. Built with pure Python 3.12 stdlib for sub-second startup and tiny 128 MB RAM footprint.

- **Run hosted on Apify Store (Pay-Per-Event)**: https://apify.com/panzertg/app-store-aso-reviews-intel

## What You Can Do (6 Modes in 1 Actor)

| Mode | Output | Best For |
| :--- | :--- | :--- |
| **`reviews`** | Multi-country customer reviews (up to 500/country) + sentiment score + complaint category tags (`crash_bug`, `pricing_subscription`, `ads`, `login_account`, `performance_battery`, `sync_data`, `ui_ux`, `support`, `missing_feature`) + **`onlyNew` delta mode** | Scheduled Slack/Discord/n8n/Make alerts, Voice-of-Customer pipelines |
| **`version_sentiment`** | Compact JSON (<5 KB) grouping reviews by app version with average rating, delta vs. previous release, automatic `regressionAlert`, and top complaint clusters | AI Agents (MCP), release-monitoring workflows (*"Did yesterday's update break our app?"*) |
| **`aso_keyword`** | Keyword search rank tracking (up to top 200), official Apple autocomplete hints across 45+ storefronts, **Difficulty (0–100)**, **Popularity Proxy (0–100)**, **Opportunity (0–100)**, and Top 10 snapshot | ASO keyword research, indie dev & growth teams |
| **`app_details`** | Full metadata & release notes via batch lookup (accepts App IDs, App Store URLs, or bundle IDs) | Competitor release tracking, pricing monitors |
| **`charts`** | Official Apple `top-free` and `top-paid` rankings (1–100), optionally enriched with rating, review count, version, and price | Market intelligence & trend tracking |
| **`search`** | Flat keyword search listings with rank and full app metadata | Bulk app discovery |

## Sample Output: Before vs. After Release Regression (`version_sentiment`)

Catch broken iOS releases right after shipping without reading hundreds of raw reviews:

```json
{
  "appId": "1232780281",
  "country": "us",
  "reviewsAnalyzed": 200,
  "latestVersion": "2.5.0",
  "latestVersionAvgRating": 2.41,
  "latestVersionDeltaVsPrev": -1.89,
  "regressionAlert": true,
  "topOverallComplaints": [
    { "category": "crash_bug", "count": 47 },
    { "category": "sync_data", "count": 21 }
  ]
}
```

## Transparent Pay-Per-Event Pricing

No browser overhead. No residential proxies needed.

| Event | Price (USD) | Notes |
| :--- | :--- | :--- |
| `apify-actor-start` | `$0.00005` | Official start event (per 128 MB unit) |
| `review` | `$0.00015` | `$0.15` per 1,000 reviews (includes sentiment & complaint tags) |
| `app-details` | `$0.0005` | Per app profile fetched |
| `chart-item` | `$0.0002` | Per ranked app on top charts |
| `search-item` | `$0.0002` | Per app in keyword search mode |
| `version-sentiment-report` | `$0.002` | Full version-over-version regression & complaint report |
| `aso-keyword-report` | `$0.005` | Full keyword report + autocomplete hints + rank tracking |

Respects `maxTotalChargeUsd` budget limits automatically.

## Example Inputs

### 1. Monitor Only New 1–2 Star Reviews (Scheduled Delta Mode)
```json
{
  "mode": "reviews",
  "apps": ["https://apps.apple.com/us/app/notion-notes-tasks-ai/id1232780281"],
  "countries": ["us", "gb"],
  "maxPages": 2,
  "minRating": 1,
  "maxRating": 2,
  "onlyNew": true,
  "includeSentiment": true
}
```

### 2. Version-over-Version Sentiment Regression Report (AI Agent / MCP)
```json
{
  "mode": "version_sentiment",
  "apps": ["1232780281"],
  "countries": ["us"],
  "maxPages": 4
}
```

### 3. ASO Keyword Intel & Rank Tracking
```json
{
  "mode": "aso_keyword",
  "keywords": ["ai notes", "markdown notes", "second brain"],
  "apps": ["1232780281"],
  "countries": ["us", "jp"],
  "searchLimit": 100,
  "includeHints": true
}
```

## Use as an MCP Server Tool (Claude, Cursor, Windsurf, n8n)

Connect directly via Apify's hosted MCP endpoint:

```json
{
  "mcpServers": {
    "apify": {
      "type": "http",
      "url": "https://mcp.apify.com/?tools=panzertg~app-store-aso-reviews-intel"
    }
  }
}
```

## Companion Offline Tool

Need a zero-upload local HTML workbench to compare before/after release CSV or JSON exports side-by-side (with two-proportion z-test significance, complaint delta matrix, emerging 1–2★ keywords & Markdown/PDF export)?
- **English standalone edition (Ko-fi, instant download)**: https://ko-fi.com/s/3053f1bca2
- **中文离线买断版（爱发电，支付后自动发货）**: https://afdian.com/item/75d828c2f1f511f19c5c52540083324c

## Run Locally (Zero External Dependencies)

```bash
python -m src --input '{"mode":"aso_keyword","keywords":["ai notes"],"countries":["us"],"searchLimit":25}'
```

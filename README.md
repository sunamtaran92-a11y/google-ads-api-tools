# Google Ads API MCP

Connects the Google Ads API to Claude over MCP, so campaigns can be analysed
against real account data.

**Status:** read-only reporting. Every tool issues `GoogleAdsService.SearchStream`
and nothing else. No mutate operations are implemented.

## Tools

| Tool | Purpose | Services called |
|---|---|---|
| `list_accessible_customers` | Lists accounts reachable by the token | `CustomerService` |
| `run_gaql` | Arbitrary GAQL, SELECT only | `GoogleAdsService` |
| `campaign_performance` | Clicks / cost / conv / CTR / CPC / CPA per campaign | `GoogleAdsService` |
| `budget_pacing` | Spend vs daily budget, under/over flags | `GoogleAdsService` |
| `ad_disapprovals` | Non-approved ads with reasons | `GoogleAdsService` |
| `search_terms` | Search terms with spend, flags zero-conversion spend | `GoogleAdsService` |

That table is exactly what the code calls. Nothing more.

## Stack

Python · `google-ads` 31.1.0 (API v24) · `mcp` (FastMCP) · OAuth 2.0 user auth

## Access level

Runs under Test Account Access. Verified working: `list_accessible_customers`
returns live results. Queries against non-test accounts return
`The developer token is only approved for use with test accounts` — expected
at this access level.

## Roadmap

- **M1 — read-only reporting** ← current
- M2 — keyword research (`KeywordPlanIdeaService`, `KeywordPlanService`)
- M3 — recommendations, read and review (`RecommendationService`)
- M4 — writes behind a confirm gate (`CampaignService`, `AdGroupCriterionService`)
- M5 — BigQuery pipeline

## Setup

```bash
pip install -r requirements.txt
cp google-ads.yaml.example google-ads.yaml   # then fill it in
```

Requires a developer token, an OAuth client from a Google Cloud project with the
Google Ads API enabled, and a refresh token generated via
`google.ads.googleads.util.generate_user_credentials`.

`google-ads.yaml` holds your developer token and refresh token. It is gitignored.
Never commit it.

### Connect to Claude

```json
{
  "mcpServers": {
    "google-ads": {
      "command": "python",
      "args": ["/absolute/path/to/server.py"],
      "env": {
        "GOOGLE_ADS_CONFIGURATION_FILE_PATH": "/absolute/path/to/google-ads.yaml"
      }
    }
  }
}
```

## Notes

Money is returned in micros: `cost_micros: 1000000` = 1 unit of account currency.

Customer IDs are passed without dashes in API calls.

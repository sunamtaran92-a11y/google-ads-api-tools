# Google Ads API MCP

Connects the Google Ads API to Claude over MCP, so campaigns can be analysed and
managed against real account data.

## Reads

Every read tool issues `GoogleAdsService.SearchStream` and nothing else.

| Tool | Purpose |
|---|---|
| `list_accessible_customers` | Accounts reachable by the token |
| `run_gaql` | Arbitrary GAQL, SELECT only |
| `campaign_performance` | Clicks / cost / conv / CTR / CPC / CPA per campaign |
| `budget_pacing` | Spend vs daily budget, under/over flags |
| `ad_disapprovals` | Non-approved ads with reasons |
| `search_terms` | Search terms with spend, flags zero-conversion spend |

## Writes

Writes are gated. Nothing mutates directly.

| Tool | Purpose |
|---|---|
| `propose_campaign_status` | Stage ENABLED / PAUSED on a campaign |
| `propose_campaign_budget` | Stage a daily budget change |
| `propose_keyword_status` | Stage ENABLED / PAUSED on a keyword |
| `propose_campaign_negatives` | Stage campaign-level negative keywords |
| `apply_change` | Execute a staged change, by token |
| `list_pending_changes` | Show what is staged but not applied |

Each `propose_*` returns a plan and a single-use confirmation token and changes
nothing. `apply_change` executes only what a `propose_*` staged. Tokens expire
after 10 minutes.

An LLM proposing a change is useful; an LLM applying one to a live client account
unreviewed is a different risk class. Hence the gate.

## Services called

| Service | Used for | Permissible use |
|---|---|---|
| `GoogleAdsService` | GAQL via Search / SearchStream | Reporting |
| `CustomerService` | ListAccessibleCustomers | Reporting |
| `CampaignService` | Campaign status | Ad creation / management |
| `CampaignBudgetService` | Daily budgets | Ad creation / management |
| `AdGroupCriterionService` | Keyword status | Ad creation / management |
| `CampaignCriterionService` | Campaign negative keywords | Ad creation / management |

That table is exactly what the code calls. Nothing more.

## Stack

Python · `google-ads` 31.1.0 (API v24) · `mcp` (FastMCP) · OAuth 2.0 user auth

## Access level

Runs under Test Account Access. `list_accessible_customers` returns live results.
Calls against non-test accounts return `The developer token is only approved for use with test accounts` — expected at this level, for both reads and writes.

## Setup

```bash
pip install -r requirements.txt
cp google-ads.yaml.example google-ads.yaml   # then fill it in
```

Requires a developer token, an OAuth client from a Google Cloud project with the
Google Ads API enabled, and a refresh token from
`google.ads.googleads.util.generate_user_credentials`.

`google-ads.yaml` holds your developer token and refresh token. It is gitignored.
Never commit it.

## Notes

Money is in micros: `cost_micros: 1000000` = 1 unit of account currency.
Customer IDs are passed without dashes.

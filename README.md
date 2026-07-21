# Google Ads API MCP

Connects the Google Ads API to Claude over MCP, so campaigns can be analysed and
managed against real account data.

19 tools across 8 API services. Reads are direct; every write is gated.

## Reads

These issue `GoogleAdsService.SearchStream` and nothing else.

| Tool | Purpose |
|---|---|
| `list_accessible_customers` | Accounts reachable by the token |
| `run_gaql` | Arbitrary GAQL, SELECT only |
| `campaign_performance` | Clicks / cost / conv / CTR / CPC / CPA per campaign |
| `budget_pacing` | Spend vs daily budget, under/over flags |
| `ad_disapprovals` | Non-approved ads with reasons |
| `search_terms` | Search terms with spend, flags zero-conversion spend |

## Keyword planning

Read-only. These issue `KeywordPlanIdeaService` and nothing else.

| Tool | Purpose |
|---|---|
| `keyword_ideas` | Ideas from seed terms and/or a landing page, with volume and competition |
| `keyword_historical_metrics` | Historical volume and competition for named keywords |
| `keyword_forecast` | Forecast clicks, cost, conversions, CPC and CPA at a given bid and budget |

## Writes

Writes are gated. Nothing mutates directly.

| Tool | Purpose |
|---|---|
| `propose_campaign_status` | Stage ENABLED / PAUSED on a campaign |
| `propose_campaign_budget` | Stage a daily budget change |
| `propose_keyword_status` | Stage ENABLED / PAUSED on a keyword |
| `propose_campaign_negatives` | Stage campaign-level negative keywords |
| `propose_create_client_account` | Stage a new client account under the manager account |
| `propose_rename_account` | Stage an account's descriptive name |
| `propose_account_auto_tagging` | Stage an account's auto-tagging setting |
| `propose_create_search_campaign` | Stage a Search campaign: budget, campaign, ad group, keywords |
| `apply_change` | Execute a staged change, by token |
| `list_pending_changes` | Show what is staged but not applied |

Each `propose_*` returns a plan and a single-use confirmation token and changes
nothing. `apply_change` executes only what a `propose_*` staged. Tokens expire
after 10 minutes.

An LLM proposing a change is useful; an LLM applying one to a live client account
unreviewed is a different risk class. Hence the gate.

Two more guardrails follow from that: `propose_create_search_campaign` defaults
the campaign to PAUSED and creates no ads, so nothing can serve until you review
it in the UI; and `run_gaql` rejects any statement that is not a SELECT.

## Services called

| Service | Used for | Permissible use |
|---|---|---|
| `GoogleAdsService` | GAQL via SearchStream | Reporting |
| `CustomerService` | ListAccessibleCustomers; CreateCustomerClient; MutateCustomer | Reporting; Ad creation / management |
| `CampaignService` | Campaign creation and status | Ad creation / management |
| `CampaignBudgetService` | Budget creation and daily budgets | Ad creation / management |
| `AdGroupService` | Ad group creation | Ad creation / management |
| `AdGroupCriterionService` | Keyword creation and status | Ad creation / management |
| `CampaignCriterionService` | Campaign negative keywords | Ad creation / management |
| `KeywordPlanIdeaService` | Keyword ideas, historical metrics, forecasts | Researching keywords and recommendations |

That table is exactly what the code calls. Nothing more.

## Layout

| Module | Contents |
|---|---|
| `server.py` | Client loading, reporting tools, module registration |
| `planning.py` | Keyword ideas, historical metrics, forecasts |
| `mutations.py` | The confirmation gate; campaign, budget, keyword and negative changes |
| `accounts.py` | Account creation, account settings, campaign creation |

## Stack

Python · `google-ads` 31.1.0 (API v24) · `mcp` (FastMCP) · OAuth 2.0 user auth

## Access level

Runs under Explorer Access. `list_accessible_customers` and GAQL reads against
production accounts return live results. Keyword planning (`KeywordPlanIdeaService`)
and account creation (`CustomerService.CreateCustomerClient`) return
`This method is not allowed for use with explorer access. Please apply for basic or standard access.` —
the two capabilities Basic Access unblocks. Explorer also caps production usage at
2,880 operations per day; Basic raises this to 15,000.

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

# Google Ads API Tools

Internal automation tool for managing Google Ads campaigns 
across multiple client accounts using the Google Ads API.

## Features
- **Campaign Management** — Create, update, and pause campaigns 
  across all client accounts via the API
- **Budget Pacing Monitor** — Hourly checks comparing live spend 
  to daily targets with green/yellow/red alerts
- **Disapproval Detection** — Daily scan of ad approval status 
  across all accounts with instant notifications
- **BigQuery Pipeline** — Campaign data pulled via GAQL and loaded 
  into BigQuery for cross-account SQL analysis
- **App Conversion Tracking** — In-app events tracked and synced 
  back to Google Ads via AppConversionTrackingService
- **Remarketing Audiences** — Audience lists built and managed 
  via RemarketingActionService

## API Services Used
| Service | Purpose |
|---------|---------|
| GoogleAdsService | GAQL performance queries |
| CampaignService | Campaign creation and management |
| AdGroupAdService | Ad management and disapproval monitoring |
| CampaignBudgetService | Budget pacing and monitoring |
| ConversionActionService | Conversion tracking management |
| AppConversionTrackingService | In-app event tracking |
| RemarketingActionService | Remarketing audience management |
| CustomerService | Account-level data retrieval |

## Tech Stack
- Google Ads API
- Google BigQuery
- GAQL
- Python
- OAuth 2.0

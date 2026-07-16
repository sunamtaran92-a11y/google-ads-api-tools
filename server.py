"""
Google Ads MCP Server — read-only reporting layer.

Exposes the Google Ads API to Claude over MCP so campaigns can be analysed and
planned against real account data.

Read tools live in this file: every one issues GoogleAdsService.Search /
SearchStream and nothing else.

Modules:
    server.py      reporting (read-only)
    planning.py    keyword ideas, historical metrics, forecasts (read-only)
    mutations.py   campaign / budget / keyword / negative changes (gated)
    accounts.py    account creation, account settings, campaign creation (gated)

Every write is gated: a propose_* tool returns a plan and a single-use
confirmation token, and nothing is written until apply_change is called with
that token. An LLM proposing a change is useful; an LLM applying one to a live
client account unreviewed is a different risk class.

Permissible use:
    Reporting                       server.py
    Researching keywords            planning.py
    Ad creation / management        mutations.py, accounts.py
    Account creation / management   accounts.py
"""

from __future__ import annotations

import os
import sys
from typing import Any

from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("google-ads")

# --------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------

_CONFIG_PATH = os.environ.get("GOOGLE_ADS_CONFIGURATION_FILE_PATH", "google-ads.yaml")
# Newest version supported by google-ads 31.1.0. Bump when you bump the library.
_API_VERSION = "v24"

_client: GoogleAdsClient | None = None


def get_client() -> GoogleAdsClient:
    """Load and memoise the Google Ads client."""
    global _client
    if _client is None:
        if not os.path.exists(_CONFIG_PATH):
            raise RuntimeError(
                f"No config at {_CONFIG_PATH}. Copy google-ads.yaml.example to "
                f"google-ads.yaml and fill it in. See README.md."
            )
        _client = GoogleAdsClient.load_from_storage(
            path=_CONFIG_PATH, version=_API_VERSION
        )
    return _client


def _norm(customer_id: str) -> str:
    """Strip dashes — the API wants bare digits."""
    return customer_id.replace("-", "").strip()


def _fmt_error(e: GoogleAdsException) -> str:
    lines = [f"Request failed (request_id={e.request_id})"]
    for err in e.failure.errors:
        lines.append(f"  · {err.message}")
        if err.location:
            path = ".".join(
                fpe.field_name for fpe in err.location.field_path_elements
            )
            if path:
                lines.append(f"    at: {path}")
    return "\n".join(lines)


def _rows(customer_id: str, query: str) -> list[dict[str, Any]]:
    """Run GAQL and flatten each row to a dict via proto_plus."""
    client = get_client()
    service = client.get_service("GoogleAdsService")
    out: list[dict[str, Any]] = []
    stream = service.search_stream(customer_id=_norm(customer_id), query=query)
    for batch in stream:
        for row in batch.results:
            # use_integers_for_enums defaults to True, which renders
            # campaign.status as 2 rather than "ENABLED". We want names.
            out.append(
                type(row).to_dict(
                    row,
                    use_integers_for_enums=False,
                    preserving_proto_field_name=True,
                )
            )
    return out


def _micros(v: Any) -> float | None:
    """Google returns money in micros. 1_000_000 micros = 1 unit."""
    return None if v is None else round(int(v) / 1_000_000, 2)


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------


@mcp.tool()
def list_accessible_customers() -> str:
    """List every Google Ads account this token can reach.

    Start here — it confirms auth works and gives you customer IDs for the
    other tools.
    """
    try:
        client = get_client()
        service = client.get_service("CustomerService")
        resp = service.list_accessible_customers()
        if not resp.resource_names:
            return "No accessible customers. Check login_customer_id in google-ads.yaml."
        ids = [rn.split("/")[-1] for rn in resp.resource_names]
        return "Accessible customer IDs:\n" + "\n".join(f"  · {i}" for i in ids)
    except GoogleAdsException as e:
        return _fmt_error(e)
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"


@mcp.tool()
def run_gaql(customer_id: str, query: str) -> str:
    """Run an arbitrary GAQL query and return the rows as JSON.

    This is the general-purpose escape hatch — anything the other tools don't
    cover, express as GAQL here.

    Read-only: rejects anything that isn't a SELECT.

    Args:
        customer_id: Target account, e.g. "123-456-7890" or "1234567890".
        query: A GAQL SELECT statement.
    """
    if not query.strip().upper().startswith("SELECT"):
        return "Rejected: run_gaql only accepts SELECT queries."
    try:
        import json

        rows = _rows(customer_id, query)
        if not rows:
            return "Query returned no rows."
        return json.dumps(rows, indent=2, default=str)
    except GoogleAdsException as e:
        return _fmt_error(e)
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"


@mcp.tool()
def campaign_performance(customer_id: str, days: int = 30) -> str:
    """Campaign-level performance for the last N days.

    Returns clicks, impressions, cost, conversions, CTR, CPC and CPA per
    campaign — the baseline view for judging what an account is doing.

    Args:
        customer_id: Target account.
        days: Lookback window. One of 7, 14, 30. Defaults to 30.
    """
    window = {7: "LAST_7_DAYS", 14: "LAST_14_DAYS", 30: "LAST_30_DAYS"}.get(days)
    if window is None:
        return "days must be one of 7, 14, 30."

    query = f"""
        SELECT
          campaign.id,
          campaign.name,
          campaign.status,
          campaign.advertising_channel_type,
          metrics.clicks,
          metrics.impressions,
          metrics.cost_micros,
          metrics.conversions,
          metrics.ctr,
          metrics.average_cpc
        FROM campaign
        WHERE segments.date DURING {window}
          AND campaign.status != 'REMOVED'
        ORDER BY metrics.cost_micros DESC
    """
    try:
        rows = _rows(customer_id, query)
        if not rows:
            return f"No campaign data in the last {days} days."

        lines = [f"Campaign performance — last {days} days", ""]
        tot_cost = tot_conv = 0.0
        for r in rows:
            c = r.get("campaign", {})
            m = r.get("metrics", {})
            cost = _micros(m.get("cost_micros", 0)) or 0.0
            conv = float(m.get("conversions", 0) or 0)
            tot_cost += cost
            tot_conv += conv
            cpa = round(cost / conv, 2) if conv else None
            lines.append(
                f"{c.get('name')}  [{c.get('status')}]\n"
                f"   cost {cost}   clicks {m.get('clicks', 0)}   "
                f"impr {m.get('impressions', 0)}   conv {conv}   "
                f"ctr {round(float(m.get('ctr', 0) or 0) * 100, 2)}%   "
                f"cpc {_micros(m.get('average_cpc', 0))}   "
                f"cpa {cpa if cpa is not None else '—'}"
            )
        blended = round(tot_cost / tot_conv, 2) if tot_conv else "—"
        lines += ["", f"TOTAL  cost {round(tot_cost,2)}  conv {tot_conv}  blended CPA {blended}"]
        return "\n".join(lines)
    except GoogleAdsException as e:
        return _fmt_error(e)
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"


@mcp.tool()
def budget_pacing(customer_id: str) -> str:
    """Today's spend against each campaign's daily budget.

    Flags under- and over-pacing campaigns. This is the read half of the
    pacing monitor — it reports, it does not adjust anything.
    """
    query = """
        SELECT
          campaign.id,
          campaign.name,
          campaign.status,
          campaign_budget.amount_micros,
          metrics.cost_micros
        FROM campaign
        WHERE segments.date DURING TODAY
          AND campaign.status = 'ENABLED'
    """
    try:
        rows = _rows(customer_id, query)
        if not rows:
            return "No enabled campaigns with spend today."

        lines = ["Budget pacing — today", ""]
        for r in rows:
            name = r.get("campaign", {}).get("name")
            budget = _micros(r.get("campaign_budget", {}).get("amount_micros", 0)) or 0.0
            spend = _micros(r.get("metrics", {}).get("cost_micros", 0)) or 0.0
            pct = round((spend / budget) * 100, 1) if budget else 0.0
            flag = "OK"
            if budget:
                if pct > 95:
                    flag = "OVER"
                elif pct < 50:
                    flag = "UNDER"
            lines.append(f"[{flag:5}] {name}: {spend} / {budget} ({pct}%)")
        return "\n".join(lines)
    except GoogleAdsException as e:
        return _fmt_error(e)
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"


@mcp.tool()
def ad_disapprovals(customer_id: str) -> str:
    """Every non-approved ad in the account, with the reason.

    Surfaces disapprovals and limited-approval ads so they can be fixed.
    """
    query = """
        SELECT
          campaign.name,
          ad_group.name,
          ad_group_ad.ad.id,
          ad_group_ad.status,
          ad_group_ad.policy_summary.approval_status,
          ad_group_ad.policy_summary.review_status
        FROM ad_group_ad
        WHERE ad_group_ad.policy_summary.approval_status != 'APPROVED'
          AND ad_group_ad.status != 'REMOVED'
    """
    try:
        rows = _rows(customer_id, query)
        if not rows:
            return "No disapproved or limited ads. Account is clean."

        lines = [f"{len(rows)} ad(s) not fully approved", ""]
        for r in rows:
            ps = r.get("ad_group_ad", {}).get("policy_summary", {})
            lines.append(
                f"· {r.get('campaign', {}).get('name')} / "
                f"{r.get('ad_group', {}).get('name')} / "
                f"ad {r.get('ad_group_ad', {}).get('ad', {}).get('id')}\n"
                f"    approval: {ps.get('approval_status')}   "
                f"review: {ps.get('review_status')}"
            )
        return "\n".join(lines)
    except GoogleAdsException as e:
        return _fmt_error(e)
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"


@mcp.tool()
def search_terms(customer_id: str, days: int = 30, min_impressions: int = 10) -> str:
    """Search terms that triggered ads — the raw material for negatives.

    Args:
        customer_id: Target account.
        days: Lookback window. One of 7, 14, 30.
        min_impressions: Ignore terms below this impression count.
    """
    window = {7: "LAST_7_DAYS", 14: "LAST_14_DAYS", 30: "LAST_30_DAYS"}.get(days)
    if window is None:
        return "days must be one of 7, 14, 30."

    query = f"""
        SELECT
          search_term_view.search_term,
          segments.search_term_match_type,
          campaign.name,
          metrics.clicks,
          metrics.impressions,
          metrics.cost_micros,
          metrics.conversions
Google Ads MCP Server — read-only reporting layer.

Exposes the Google Ads API to Claude over MCP so campaigns can be analysed and
planned against real account data.

Read tools live in this file: every one issues GoogleAdsService.Search /
SearchStream and nothing else.

Modules:
    server.py      reporting (read-only)
    planning.py    keyword ideas, historical metrics, forecasts (read-only)
    mutations.py   campaign / budget / keyword / negative changes (gated)
    accounts.py    account creation, account settings, campaign creation (gated)

Every write is gated: a propose_* tool returns a plan and a single-use
confirmation token, and nothing is written until apply_change is called with
that token. An LLM proposing a change is useful; an LLM applying one to a live
client account unreviewed is a different risk class.

Permissible use:
    Reporting                       server.py
    Researching keywords            planning.py
    Ad creation / management        mutations.py, accounts.py
    Account creation / management   accounts.py
"""

from __future__ import annotations

import os
import sys
from typing import Any

from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("google-ads")

# --------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------

_CONFIG_PATH = os.environ.get("GOOGLE_ADS_CONFIGURATION_FILE_PATH", "google-ads.yaml")
# Newest version supported by google-ads 31.1.0. Bump when you bump the library.
_API_VERSION = "v24"

_client: GoogleAdsClient | None = None


def get_client() -> GoogleAdsClient:
    """Load and memoise the Google Ads client."""
    global _client
    if _client is None:
        if not os.path.exists(_CONFIG_PATH):
            raise RuntimeError(
                f"No config at {_CONFIG_PATH}. Copy google-ads.yaml.example to "
                f"google-ads.yaml and fill it in. See README.md."
            )
        _client = GoogleAdsClient.load_from_storage(
            path=_CONFIG_PATH, version=_API_VERSION
        )
    return _client


def _norm(customer_id: str) -> str:
    """Strip dashes — the API wants bare digits."""
    return customer_id.replace("-", "").strip()


def _fmt_error(e: GoogleAdsException) -> str:
    lines = [f"Request failed (request_id={e.request_id})"]
    for err in e.failure.errors:
        lines.append(f"  · {err.message}")
        if err.location:
            path = ".".join(
                fpe.field_name for fpe in err.location.field_path_elements
            )
            if path:
                lines.append(f"    at: {path}")
    return "\n".join(lines)


def _rows(customer_id: str, query: str) -> list[dict[str, Any]]:
    """Run GAQL and flatten each row to a dict via proto_plus."""
    client = get_client()
    service = client.get_service("GoogleAdsService")
    out: list[dict[str, Any]] = []
    stream = service.search_stream(customer_id=_norm(customer_id), query=query)
    for batch in stream:
        for row in batch.results:
            # use_integers_for_enums defaults to True, which renders
            # campaign.status as 2 rather than "ENABLED". We want names.
            out.append(
                type(row).to_dict(
                    row,
                    use_integers_for_enums=False,
                    preserving_proto_field_name=True,
                )
            )
    return out


def _micros(v: Any) -> float | None:
    """Google returns money in micros. 1_000_000 micros = 1 unit."""
    return None if v is None else round(int(v) / 1_000_000, 2)


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------


@mcp.tool()
def list_accessible_customers() -> str:
    """List every Google Ads account this token can reach.

    Start here — it confirms auth works and gives you customer IDs for the
    other tools.
    """
    try:
        client = get_client()
        service = client.get_service("CustomerService")
        resp = service.list_accessible_customers()
        if not resp.resource_names:
            return "No accessible customers. Check login_customer_id in google-ads.yaml."
        ids = [rn.split("/")[-1] for rn in resp.resource_names]
        return "Accessible customer IDs:\n" + "\n".join(f"  · {i}" for i in ids)
    except GoogleAdsException as e:
        return _fmt_error(e)
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"


@mcp.tool()
def run_gaql(customer_id: str, query: str) -> str:
    """Run an arbitrary GAQL query and return the rows as JSON.

    This is the general-purpose escape hatch — anything the other tools don't
    cover, express as GAQL here.

    Read-only: rejects anything that isn't a SELECT.

    Args:
        customer_id: Target account, e.g. "123-456-7890" or "1234567890".
        query: A GAQL SELECT statement.
    """
    if not query.strip().upper().startswith("SELECT"):
        return "Rejected: run_gaql only accepts SELECT queries."
    try:
        import json

        rows = _rows(customer_id, query)
        if not rows:
            return "Query returned no rows."
        return json.dumps(rows, indent=2, default=str)
    except GoogleAdsException as e:
        return _fmt_error(e)
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"


@mcp.tool()
def campaign_performance(customer_id: str, days: int = 30) -> str:
    """Campaign-level performance for the last N days.

    Returns clicks, impressions, cost, conversions, CTR, CPC and CPA per
    campaign — the baseline view for judging what an account is doing.

    Args:
        customer_id: Target account.
        days: Lookback window. One of 7, 14, 30. Defaults to 30.
    """
    window = {7: "LAST_7_DAYS", 14: "LAST_14_DAYS", 30: "LAST_30_DAYS"}.get(days)
    if window is None:
        return "days must be one of 7, 14, 30."

    query = f"""
        SELECT
          campaign.id,
          campaign.name,
          campaign.status,
          campaign.advertising_channel_type,
          metrics.clicks,
          metrics.impressions,
          metrics.cost_micros,
          metrics.conversions,
          metrics.ctr,
          metrics.average_cpc
        FROM campaign
        WHERE segments.date DURING {window}
          AND campaign.status != 'REMOVED'
        ORDER BY metrics.cost_micros DESC
    """
    try:
        rows = _rows(customer_id, query)
        if not rows:
            return f"No campaign data in the last {days} days."

        lines = [f"Campaign performance — last {days} days", ""]
        tot_cost = tot_conv = 0.0
        for r in rows:
            c = r.get("campaign", {})
            m = r.get("metrics", {})
            cost = _micros(m.get("cost_micros", 0)) or 0.0
            conv = float(m.get("conversions", 0) or 0)
            tot_cost += cost
            tot_conv += conv
            cpa = round(cost / conv, 2) if conv else None
            lines.append(
                f"{c.get('name')}  [{c.get('status')}]\n"
                f"   cost {cost}   clicks {m.get('clicks', 0)}   "
                f"impr {m.get('impressions', 0)}   conv {conv}   "
                f"ctr {round(float(m.get('ctr', 0) or 0) * 100, 2)}%   "
                f"cpc {_micros(m.get('average_cpc', 0))}   "
                f"cpa {cpa if cpa is not None else '—'}"
            )
        blended = round(tot_cost / tot_conv, 2) if tot_conv else "—"
        lines += ["", f"TOTAL  cost {round(tot_cost,2)}  conv {tot_conv}  blended CPA {blended}"]
        return "\n".join(lines)
    except GoogleAdsException as e:
        return _fmt_error(e)
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"


@mcp.tool()
def budget_pacing(customer_id: str) -> str:
    """Today's spend against each campaign's daily budget.

    Flags under- and over-pacing campaigns. This is the read half of the
    pacing monitor — it reports, it does not adjust anything.
    """
    query = """
        SELECT
          campaign.id,
          campaign.name,
          campaign.status,
          campaign_budget.amount_micros,
          metrics.cost_micros
        FROM campaign
        WHERE segments.date DURING TODAY
          AND campaign.status = 'ENABLED'
    """
    try:
        rows = _rows(customer_id, query)
        if not rows:
            return "No enabled campaigns with spend today."

        lines = ["Budget pacing — today", ""]
        for r in rows:
            name = r.get("campaign", {}).get("name")
            budget = _micros(r.get("campaign_budget", {}).get("amount_micros", 0)) or 0.0
            spend = _micros(r.get("metrics", {}).get("cost_micros", 0)) or 0.0
            pct = round((spend / budget) * 100, 1) if budget else 0.0
            flag = "OK"
            if budget:
                if pct > 95:
                    flag = "OVER"
                elif pct < 50:
                    flag = "UNDER"
            lines.append(f"[{flag:5}] {name}: {spend} / {budget} ({pct}%)")
        return "\n".join(lines)
    except GoogleAdsException as e:
        return _fmt_error(e)
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"


@mcp.tool()
def ad_disapprovals(customer_id: str) -> str:
    """Every non-approved ad in the account, with the reason.

    Surfaces disapprovals and limited-approval ads so they can be fixed.
    """
    query = """
        SELECT
          campaign.name,
          ad_group.name,
          ad_group_ad.ad.id,
          ad_group_ad.status,
          ad_group_ad.policy_summary.approval_status,
          ad_group_ad.policy_summary.review_status
        FROM ad_group_ad
        WHERE ad_group_ad.policy_summary.approval_status != 'APPROVED'
          AND ad_group_ad.status != 'REMOVED'
    """
    try:
        rows = _rows(customer_id, query)
        if not rows:
            return "No disapproved or limited ads. Account is clean."

        lines = [f"{len(rows)} ad(s) not fully approved", ""]
        for r in rows:
            ps = r.get("ad_group_ad", {}).get("policy_summary", {})
            lines.append(
                f"· {r.get('campaign', {}).get('name')} / "
                f"{r.get('ad_group', {}).get('name')} / "
                f"ad {r.get('ad_group_ad', {}).get('ad', {}).get('id')}\n"
                f"    approval: {ps.get('approval_status')}   "
                f"review: {ps.get('review_status')}"
            )
        return "\n".join(lines)
    except GoogleAdsException as e:
        return _fmt_error(e)
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"


@mcp.tool()
def search_terms(customer_id: str, days: int = 30, min_impressions: int = 10) -> str:
    """Search terms that triggered ads — the raw material for negatives.

    Args:
        customer_id: Target account.
        days: Lookback window. One of 7, 14, 30.
        min_impressions: Ignore terms below this impression count.
    """
    window = {7: "LAST_7_DAYS", 14: "LAST_14_DAYS", 30: "LAST_30_DAYS"}.get(days)
    if window is None:
        return "days must be one of 7, 14, 30."

    query = f"""
        SELECT
          search_term_view.search_term,
          segments.search_term_match_type,
          campaign.name,
          metrics.clicks,
          metrics.impressions,
          metrics.cost_micros,
          metrics.conversions
        FROM search_term_view
        WHERE segments.date DURING {window}
          AND metrics.impressions >= {int(min_impressions)}
        ORDER BY metrics.cost_micros DESC
        LIMIT 200
    """
    try:
        rows = _rows(customer_id, query)
        if not rows:
            return "No search terms above that impression threshold."

        lines = [f"Search terms — last {days} days, min {min_impressions} impressions", ""]
        for r in rows:
            m = r.get("metrics", {})
            conv = float(m.get("conversions", 0) or 0)
            lines.append(
                f"· \"{r.get('search_term_view', {}).get('search_term')}\" "
                f"[{r.get('segments', {}).get('search_term_match_type')}]  "
                f"cost {_micros(m.get('cost_micros', 0))}  "
                f"clicks {m.get('clicks', 0)}  conv {conv}"
                + ("   ← spend, no conversions" if not conv and (m.get("clicks") or 0) > 0 else "")
            )
        return "\n".join(lines)
    except GoogleAdsException as e:
        return _fmt_error(e)
    except Exception as e:  # noqa: BLE001
        return f"Error: {e}"


# --------------------------------------------------------------------------
# Write tools
# --------------------------------------------------------------------------

for _mod in ("mutations", "planning", "accounts"):
    try:
        __import__(_mod).register(mcp, get_client)
    except ImportError:
        # Module absent — that capability is simply unavailable.
        pass


if __name__ == "__main__":
    try:
        mcp.run()
    except KeyboardInterrupt:
        sys.exit(0)

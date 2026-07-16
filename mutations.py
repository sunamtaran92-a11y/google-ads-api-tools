"""
Google Ads MCP — write operations.

Every function here changes a live Google Ads account. They are separated from
the read-only tools in server.py deliberately, and they are all gated:

    propose_*  -> returns a plan and a confirmation token. Changes nothing.
    apply_change(token) -> executes the plan the token refers to.

Nothing mutates without a human seeing the plan and passing the token back.
An LLM proposing a change is useful; an LLM applying one to a live client
account unreviewed is a different risk class.

Permissible use: these calls require "Ad creation / management". The read-only
tools in server.py only require "Reporting".
"""

from __future__ import annotations

import secrets
import time
from typing import Any, Callable

from google.ads.googleads.errors import GoogleAdsException
from google.api_core import protobuf_helpers

# --------------------------------------------------------------------------
# Confirmation gate
# --------------------------------------------------------------------------

_PENDING: dict[str, dict[str, Any]] = {}
_TTL_SECONDS = 600


def _stage(summary: str, fn: Callable[[], str]) -> str:
    """Park a change behind a confirmation token and return the plan."""
    _expire()
    token = "chg_" + secrets.token_hex(4)
    _PENDING[token] = {"summary": summary, "fn": fn, "at": time.time()}
    return (
        f"{summary}\n\n"
        f"NOT APPLIED YET. Review the above.\n"
        f'To execute, call apply_change with confirmation_token="{token}".\n'
        f"The token expires in {_TTL_SECONDS // 60} minutes."
    )


def _expire() -> None:
    now = time.time()
    for t in [t for t, p in _PENDING.items() if now - p["at"] > _TTL_SECONDS]:
        del _PENDING[t]


def _fmt_error(e: GoogleAdsException) -> str:
    lines = [f"Request failed (request_id={e.request_id})"]
    for err in e.failure.errors:
        lines.append(f"  · {err.message}")
        if err.location:
            path = ".".join(f.field_name for f in err.location.field_path_elements)
            if path:
                lines.append(f"    at: {path}")
    return "\n".join(lines)


def _norm(cid: str) -> str:
    return cid.replace("-", "").strip()


def register(mcp, get_client):
    """Attach the write tools to the MCP server."""

    # ----------------------------------------------------------------------
    # The gate
    # ----------------------------------------------------------------------

    @mcp.tool()
    def apply_change(confirmation_token: str) -> str:
        """Execute a change previously staged by a propose_* tool.

        This is the only tool in this module that writes to a Google Ads
        account. It refuses anything it wasn't handed by a propose_* call.

        Args:
            confirmation_token: The token returned by a propose_* tool.
        """
        _expire()
        pending = _PENDING.pop(confirmation_token, None)
        if pending is None:
            return (
                "Unknown or expired confirmation token. Nothing was changed.\n"
                "Re-run the relevant propose_* tool to stage the change again."
            )
        try:
            return "APPLIED\n\n" + pending["fn"]()
        except GoogleAdsException as e:
            return "NOT APPLIED — the API rejected the change.\n\n" + _fmt_error(e)
        except Exception as e:  # noqa: BLE001
            return f"NOT APPLIED — {type(e).__name__}: {e}"

    @mcp.tool()
    def list_pending_changes() -> str:
        """Show changes staged but not yet applied."""
        _expire()
        if not _PENDING:
            return "No pending changes."
        out = []
        for t, p in _PENDING.items():
            age = int(time.time() - p["at"])
            out.append(f"· {t}  (staged {age}s ago)\n{p['summary']}")
        return "\n\n".join(out)

    # ----------------------------------------------------------------------
    # Campaign status
    # ----------------------------------------------------------------------

    @mcp.tool()
    def propose_campaign_status(customer_id: str, campaign_id: str, status: str) -> str:
        """Stage a campaign status change (ENABLED / PAUSED).

        Returns a plan and a confirmation token. Nothing changes until
        apply_change is called with that token.

        Args:
            customer_id: Target account.
            campaign_id: The campaign to change.
            status: ENABLED or PAUSED.
        """
        status = status.upper().strip()
        if status not in ("ENABLED", "PAUSED"):
            return "status must be ENABLED or PAUSED. Use REMOVED only via the Google Ads UI."

        client = get_client()
        cid = _norm(customer_id)

        def run() -> str:
            svc = client.get_service("CampaignService")
            op = client.get_type("CampaignOperation")
            camp = op.update
            camp.resource_name = svc.campaign_path(cid, campaign_id)
            camp.status = client.enums.CampaignStatusEnum[status]
            op.update_mask.CopyFrom(protobuf_helpers.field_mask(None, camp._pb))
            resp = svc.mutate_campaigns(customer_id=cid, operations=[op])
            return f"Campaign {campaign_id} set to {status}.\n  {resp.results[0].resource_name}"

        return _stage(
            f"PLAN — set campaign status\n"
            f"  account:  {customer_id}\n"
            f"  campaign: {campaign_id}\n"
            f"  status:   -> {status}",
            run,
        )

    # ----------------------------------------------------------------------
    # Campaign budget
    # ----------------------------------------------------------------------

    @mcp.tool()
    def propose_campaign_budget(customer_id: str, budget_id: str, amount: float) -> str:
        """Stage a daily budget change.

        Args:
            customer_id: Target account.
            budget_id: The campaign_budget ID (see budget_pacing / run_gaql).
            amount: New daily budget in account currency, e.g. 250.00.
        """
        if amount <= 0:
            return "amount must be greater than zero."

        client = get_client()
        cid = _norm(customer_id)
        micros = int(round(amount * 1_000_000))

        def run() -> str:
            svc = client.get_service("CampaignBudgetService")
            op = client.get_type("CampaignBudgetOperation")
            b = op.update
            b.resource_name = svc.campaign_budget_path(cid, budget_id)
            b.amount_micros = micros
            op.update_mask.CopyFrom(protobuf_helpers.field_mask(None, b._pb))
            resp = svc.mutate_campaign_budgets(customer_id=cid, operations=[op])
            return f"Budget {budget_id} set to {amount}/day.\n  {resp.results[0].resource_name}"

        return _stage(
            f"PLAN — set daily budget\n"
            f"  account: {customer_id}\n"
            f"  budget:  {budget_id}\n"
            f"  amount:  -> {amount} / day  ({micros} micros)",
            run,
        )

    # ----------------------------------------------------------------------
    # Keyword status
    # ----------------------------------------------------------------------

    @mcp.tool()
    def propose_keyword_status(
        customer_id: str, ad_group_id: str, criterion_id: str, status: str
    ) -> str:
        """Stage a keyword status change (ENABLED / PAUSED).

        Args:
            customer_id: Target account.
            ad_group_id: The ad group containing the keyword.
            criterion_id: The keyword's criterion ID.
            status: ENABLED or PAUSED.
        """
        status = status.upper().strip()
        if status not in ("ENABLED", "PAUSED"):
            return "status must be ENABLED or PAUSED."

        client = get_client()
        cid = _norm(customer_id)

        def run() -> str:
            svc = client.get_service("AdGroupCriterionService")
            op = client.get_type("AdGroupCriterionOperation")
            c = op.update
            c.resource_name = svc.ad_group_criterion_path(cid, ad_group_id, criterion_id)
            c.status = client.enums.AdGroupCriterionStatusEnum[status]
            op.update_mask.CopyFrom(protobuf_helpers.field_mask(None, c._pb))
            resp = svc.mutate_ad_group_criteria(customer_id=cid, operations=[op])
            return f"Keyword {criterion_id} set to {status}.\n  {resp.results[0].resource_name}"

        return _stage(
            f"PLAN — set keyword status\n"
            f"  account:   {customer_id}\n"
            f"  ad group:  {ad_group_id}\n"
            f"  criterion: {criterion_id}\n"
            f"  status:    -> {status}",
            run,
        )

    # ----------------------------------------------------------------------
    # Negative keywords
    # ----------------------------------------------------------------------

    @mcp.tool()
    def propose_campaign_negatives(
        customer_id: str, campaign_id: str, keywords: str, match_type: str = "EXACT"
    ) -> str:
        """Stage the addition of campaign-level negative keywords.

        The usual follow-up to search_terms: it surfaces spend with no
        conversions, this excludes those terms.

        Args:
            customer_id: Target account.
            campaign_id: The campaign to add negatives to.
            keywords: Comma-separated terms, e.g. "free, jobs, diy".
            match_type: EXACT, PHRASE or BROAD. Defaults to EXACT.
        """
        match_type = match_type.upper().strip()
        if match_type not in ("EXACT", "PHRASE", "BROAD"):
            return "match_type must be EXACT, PHRASE or BROAD."

        terms = [k.strip() for k in keywords.split(",") if k.strip()]
        if not terms:
            return "No keywords supplied."
        if len(terms) > 100:
            return f"{len(terms)} keywords is too many for one change. Split into batches of 100."

        client = get_client()
        cid = _norm(customer_id)

        def run() -> str:
            svc = client.get_service("CampaignCriterionService")
            ops = []
            for term in terms:
                op = client.get_type("CampaignCriterionOperation")
                c = op.create
                c.campaign = client.get_service("CampaignService").campaign_path(cid, campaign_id)
                c.negative = True
                c.keyword.text = term
                c.keyword.match_type = client.enums.KeywordMatchTypeEnum[match_type]
                ops.append(op)
            resp = svc.mutate_campaign_criteria(customer_id=cid, operations=ops)
            return f"Added {len(resp.results)} negative keyword(s) to campaign {campaign_id}."

        listing = "\n".join(f"    - {t}" for t in terms[:20])
        more = f"\n    … and {len(terms) - 20} more" if len(terms) > 20 else ""
        return _stage(
            f"PLAN — add campaign negative keywords\n"
            f"  account:    {customer_id}\n"
            f"  campaign:   {campaign_id}\n"
            f"  match type: {match_type}\n"
            f"  adding {len(terms)} negative(s):\n{listing}{more}",
            run,
        )

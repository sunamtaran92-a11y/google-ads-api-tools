"""
Google Ads MCP — account creation, account management, campaign creation.

Everything here that writes is gated through the same confirmation mechanism
as mutations.py: a propose_* tool returns a plan and a single-use token, and
apply_change (in mutations.py) is the only thing that executes it.

Services:
    CustomerService.CreateCustomerClient   — account creation
    CustomerService.MutateCustomer         — account management
    CampaignBudgetService.MutateCampaignBudgets  — campaign creation
    CampaignService.MutateCampaigns              — campaign creation
    AdGroupService.MutateAdGroups                — campaign creation
    AdGroupCriterionService.MutateAdGroupCriteria — campaign creation (keywords)

Permissible use: "Account creation / management" and "Ad creation / management".

Account creation makes a real Google Ads account under the manager account.
It is gated for that reason.
"""

from __future__ import annotations

from google.ads.googleads.errors import GoogleAdsException
from google.api_core import protobuf_helpers

import mutations


def _norm(cid: str) -> str:
    return cid.replace("-", "").strip()


def register(mcp, get_client):
    """Attach the account and campaign-creation tools to the MCP server."""

    _stage = mutations._stage

    # ----------------------------------------------------------------------
    # Account creation
    # ----------------------------------------------------------------------

    @mcp.tool()
    def propose_create_client_account(
        manager_customer_id: str,
        account_name: str,
        currency_code: str = "INR",
        time_zone: str = "Asia/Kolkata",
    ) -> str:
        """Stage the creation of a new client account under a manager account.

        This creates a real Google Ads account. It is staged, not executed:
        review the plan, then call apply_change with the token.

        Args:
            manager_customer_id: The manager account to create it under.
            account_name: Descriptive name for the new account.
            currency_code: ISO 4217, e.g. INR, EUR, USD. Cannot be changed later.
            time_zone: IANA time zone, e.g. Asia/Kolkata, Europe/Berlin.
                       Cannot be changed later.
        """
        if not account_name.strip():
            return "account_name is required."

        client = get_client()
        mid = _norm(manager_customer_id)

        def run() -> str:
            svc = client.get_service("CustomerService")
            cust = client.get_type("Customer")
            cust.descriptive_name = account_name
            cust.currency_code = currency_code
            cust.time_zone = time_zone
            resp = svc.create_customer_client(
                customer_id=mid, customer_client=cust
            )
            return (
                f"Created account '{account_name}'.\n"
                f"  {resp.resource_name}\n"
                f"  Currency and time zone are now fixed and cannot be changed."
            )

        return _stage(
            f"PLAN — create a NEW Google Ads account\n"
            f"  under manager: {manager_customer_id}\n"
            f"  name:          {account_name}\n"
            f"  currency:      {currency_code}   (permanent)\n"
            f"  time zone:     {time_zone}   (permanent)\n"
            f"\n"
            f"  This creates a real account. Currency and time zone cannot be\n"
            f"  changed afterwards.",
            run,
        )

    # ----------------------------------------------------------------------
    # Account management
    # ----------------------------------------------------------------------

    @mcp.tool()
    def propose_rename_account(customer_id: str, new_name: str) -> str:
        """Stage a change to an account's descriptive name.

        Args:
            customer_id: The account to rename.
            new_name: The new descriptive name.
        """
        if not new_name.strip():
            return "new_name is required."

        client = get_client()
        cid = _norm(customer_id)

        def run() -> str:
            svc = client.get_service("CustomerService")
            op = client.get_type("CustomerOperation")
            cust = op.update
            cust.resource_name = svc.customer_path(cid)
            cust.descriptive_name = new_name
            op.update_mask.CopyFrom(protobuf_helpers.field_mask(None, cust._pb))
            resp = svc.mutate_customer(customer_id=cid, operation=op)
            return f"Account {customer_id} renamed to '{new_name}'.\n  {resp.result.resource_name}"

        return _stage(
            f"PLAN — rename account\n"
            f"  account: {customer_id}\n"
            f"  name:    -> {new_name}",
            run,
        )

    @mcp.tool()
    def propose_account_auto_tagging(customer_id: str, enabled: bool) -> str:
        """Stage a change to an account's auto-tagging setting.

        Auto-tagging appends the gclid parameter to destination URLs. It is
        required for accurate conversion import and Analytics attribution.

        Args:
            customer_id: The account to change.
            enabled: True to enable auto-tagging, False to disable.
        """
        client = get_client()
        cid = _norm(customer_id)

        def run() -> str:
            svc = client.get_service("CustomerService")
            op = client.get_type("CustomerOperation")
            cust = op.update
            cust.resource_name = svc.customer_path(cid)
            cust.auto_tagging_enabled = enabled
            op.update_mask.CopyFrom(protobuf_helpers.field_mask(None, cust._pb))
            resp = svc.mutate_customer(customer_id=cid, operation=op)
            state = "enabled" if enabled else "disabled"
            return f"Auto-tagging {state} on {customer_id}.\n  {resp.result.resource_name}"

        return _stage(
            f"PLAN — set auto-tagging\n"
            f"  account:      {customer_id}\n"
            f"  auto-tagging: -> {'ENABLED' if enabled else 'DISABLED'}",
            run,
        )

    # ----------------------------------------------------------------------
    # Campaign creation
    # ----------------------------------------------------------------------

    @mcp.tool()
    def propose_create_search_campaign(
        customer_id: str,
        campaign_name: str,
        daily_budget: float,
        ad_group_name: str,
        keywords: str,
        max_cpc: float,
        match_type: str = "PHRASE",
        status: str = "PAUSED",
    ) -> str:
        """Stage the creation of a Search campaign, with budget, ad group and keywords.

        Creates in this order: campaign budget -> campaign -> ad group -> keywords.
        Defaults to PAUSED so nothing serves until you review it in the UI.

        Args:
            customer_id: Target account.
            campaign_name: Name for the new campaign.
            daily_budget: Daily budget in account currency, e.g. 200.00.
            ad_group_name: Name for the first ad group.
            keywords: Comma-separated keywords to add.
            max_cpc: Max CPC bid in account currency, e.g. 1.50.
            match_type: EXACT, PHRASE or BROAD. Defaults to PHRASE.
            status: PAUSED or ENABLED. Defaults to PAUSED.
        """
        match_type = match_type.upper().strip()
        status = status.upper().strip()
        if match_type not in ("EXACT", "PHRASE", "BROAD"):
            return "match_type must be EXACT, PHRASE or BROAD."
        if status not in ("PAUSED", "ENABLED"):
            return "status must be PAUSED or ENABLED."
        if daily_budget <= 0 or max_cpc <= 0:
            return "daily_budget and max_cpc must be greater than zero."
        terms = [k.strip() for k in keywords.split(",") if k.strip()]
        if not terms:
            return "No keywords supplied."

        client = get_client()
        cid = _norm(customer_id)

        def run() -> str:
            steps = []

            # 1. budget
            bsvc = client.get_service("CampaignBudgetService")
            bop = client.get_type("CampaignBudgetOperation")
            b = bop.create
            b.name = f"{campaign_name} budget"
            b.amount_micros = int(round(daily_budget * 1_000_000))
            b.delivery_method = client.enums.BudgetDeliveryMethodEnum.STANDARD
            b.explicitly_shared = False
            bres = bsvc.mutate_campaign_budgets(customer_id=cid, operations=[bop])
            budget_rn = bres.results[0].resource_name
            steps.append(f"  budget:   {budget_rn}")

            # 2. campaign
            csvc = client.get_service("CampaignService")
            cop = client.get_type("CampaignOperation")
            camp = cop.create
            camp.name = campaign_name
            camp.advertising_channel_type = (
                client.enums.AdvertisingChannelTypeEnum.SEARCH
            )
            camp.status = client.enums.CampaignStatusEnum[status]
            camp.campaign_budget = budget_rn
            camp.manual_cpc.enhanced_cpc_enabled = False
            camp.network_settings.target_google_search = True
            camp.network_settings.target_search_network = True
            camp.network_settings.target_content_network = False
            cres = csvc.mutate_campaigns(customer_id=cid, operations=[cop])
            camp_rn = cres.results[0].resource_name
            steps.append(f"  campaign: {camp_rn}")

            # 3. ad group
            asvc = client.get_service("AdGroupService")
            aop = client.get_type("AdGroupOperation")
            ag = aop.create
            ag.name = ad_group_name
            ag.campaign = camp_rn
            ag.type_ = client.enums.AdGroupTypeEnum.SEARCH_STANDARD
            ag.status = client.enums.AdGroupStatusEnum.ENABLED
            ag.cpc_bid_micros = int(round(max_cpc * 1_000_000))
            ares = asvc.mutate_ad_groups(customer_id=cid, operations=[aop])
            ag_rn = ares.results[0].resource_name
            steps.append(f"  ad group: {ag_rn}")

            # 4. keywords
            ksvc = client.get_service("AdGroupCriterionService")
            kops = []
            for term in terms:
                kop = client.get_type("AdGroupCriterionOperation")
                k = kop.create
                k.ad_group = ag_rn
                k.status = client.enums.AdGroupCriterionStatusEnum.ENABLED
                k.keyword.text = term
                k.keyword.match_type = client.enums.KeywordMatchTypeEnum[match_type]
                kops.append(kop)
            kres = ksvc.mutate_ad_group_criteria(customer_id=cid, operations=kops)
            steps.append(f"  keywords: {len(kres.results)} added")

            return (
                f"Created Search campaign '{campaign_name}' ({status}).\n"
                + "\n".join(steps)
                + "\n\n  No ads exist yet — add them in the Google Ads UI before enabling."
            )

        listing = "\n".join(f"    - {t}" for t in terms[:15])
        more = f"\n    … and {len(terms) - 15} more" if len(terms) > 15 else ""
        return _stage(
            f"PLAN — create Search campaign\n"
            f"  account:      {customer_id}\n"
            f"  campaign:     {campaign_name}\n"
            f"  status:       {status}\n"
            f"  daily budget: {daily_budget}\n"
            f"  ad group:     {ad_group_name}\n"
            f"  max CPC:      {max_cpc}\n"
            f"  match type:   {match_type}\n"
            f"  {len(terms)} keyword(s):\n{listing}{more}\n"
            f"\n"
            f"  Creates 4 objects: budget, campaign, ad group, keywords.\n"
            f"  No ads are created — the campaign cannot serve until you add them.",
            run,
        )

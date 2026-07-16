"""
Google Ads MCP — keyword planning and research.

Read-only. Nothing here changes an account.

Services:
    KeywordPlanIdeaService.GenerateKeywordIdeas
    KeywordPlanIdeaService.GenerateKeywordHistoricalMetrics
    KeywordPlanIdeaService.GenerateKeywordForecastMetrics

Permissible use: "Researching keywords and recommendations".

Note on forecasting: in API v24 the forecast and historical-metrics methods
live on KeywordPlanIdeaService, not KeywordPlanService. KeywordPlanService
only exposes mutate_keyword_plans.
"""

from __future__ import annotations

from google.ads.googleads.errors import GoogleAdsException


def _norm(cid: str) -> str:
    return cid.replace("-", "").strip()


def _fmt_error(e: GoogleAdsException) -> str:
    lines = [f"Request failed (request_id={e.request_id})"]
    for err in e.failure.errors:
        lines.append(f"  · {err.message}")
    return "\n".join(lines)


def _micros(v) -> float | None:
    return None if v is None else round(int(v) / 1_000_000, 2)


def register(mcp, get_client):
    """Attach the keyword planning tools to the MCP server."""

    @mcp.tool()
    def keyword_ideas(
        customer_id: str,
        seed_keywords: str = "",
        seed_url: str = "",
        language_id: str = "1000",
        location_ids: str = "2356",
        limit: int = 50,
    ) -> str:
        """Generate keyword ideas from seed terms and/or a landing page.

        Read-only research. Returns each idea with average monthly searches
        and competition, so keyword selection is made against data.

        Args:
            customer_id: Target account.
            seed_keywords: Comma-separated seeds, e.g. "moving company, removals".
            seed_url: A landing page to derive ideas from. Optional.
            language_id: Language constant. 1000 = English, 1001 = German.
            location_ids: Comma-separated geo target constants. 2356 = India,
                2276 = Germany, 2826 = United Kingdom.
            limit: Max ideas to return. Defaults to 50.
        """
        seeds = [k.strip() for k in seed_keywords.split(",") if k.strip()]
        if not seeds and not seed_url:
            return "Supply seed_keywords, seed_url, or both."

        try:
            client = get_client()
            svc = client.get_service("KeywordPlanIdeaService")
            req = client.get_type("GenerateKeywordIdeasRequest")
            req.customer_id = _norm(customer_id)
            req.language = client.get_service("GoogleAdsService").language_constant_path(
                language_id
            )
            req.geo_target_constants.extend(
                client.get_service("GoogleAdsService").geo_target_constant_path(g.strip())
                for g in location_ids.split(",")
                if g.strip()
            )
            req.keyword_plan_network = (
                client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH_AND_PARTNERS
            )

            if seeds and seed_url:
                req.keyword_and_url_seed.url = seed_url
                req.keyword_and_url_seed.keywords.extend(seeds)
            elif seeds:
                req.keyword_seed.keywords.extend(seeds)
            else:
                req.url_seed.url = seed_url

            resp = svc.generate_keyword_ideas(request=req)

            rows = []
            for i, idea in enumerate(resp):
                if i >= limit:
                    break
                m = idea.keyword_idea_metrics
                rows.append(
                    (
                        idea.text,
                        m.avg_monthly_searches or 0,
                        m.competition.name if m.competition else "UNKNOWN",
                        _micros(m.low_top_of_page_bid_micros) if m.low_top_of_page_bid_micros else None,
                        _micros(m.high_top_of_page_bid_micros) if m.high_top_of_page_bid_micros else None,
                    )
                )

            if not rows:
                return "No keyword ideas returned for those seeds."

            rows.sort(key=lambda r: r[1], reverse=True)
            out = [f"Keyword ideas ({len(rows)}), sorted by monthly searches", ""]
            for text, vol, comp, lo, hi in rows:
                bid = f"  bid {lo}–{hi}" if lo and hi else ""
                out.append(f"· {text}\n    {vol:,}/mo   competition {comp}{bid}")
            return "\n".join(out)
        except GoogleAdsException as e:
            return _fmt_error(e)
        except Exception as e:  # noqa: BLE001
            return f"Error: {e}"

    @mcp.tool()
    def keyword_historical_metrics(
        customer_id: str,
        keywords: str,
        language_id: str = "1000",
        location_ids: str = "2356",
    ) -> str:
        """Historical search volume and competition for specific keywords.

        Read-only. Use this to size demand for terms you already have,
        rather than discovering new ones.

        Args:
            customer_id: Target account.
            keywords: Comma-separated keywords to look up.
            language_id: Language constant. 1000 = English.
            location_ids: Comma-separated geo target constants.
        """
        terms = [k.strip() for k in keywords.split(",") if k.strip()]
        if not terms:
            return "No keywords supplied."

        try:
            client = get_client()
            svc = client.get_service("KeywordPlanIdeaService")
            gas = client.get_service("GoogleAdsService")
            req = client.get_type("GenerateKeywordHistoricalMetricsRequest")
            req.customer_id = _norm(customer_id)
            req.keywords.extend(terms)
            req.language = gas.language_constant_path(language_id)
            req.geo_target_constants.extend(
                gas.geo_target_constant_path(g.strip())
                for g in location_ids.split(",")
                if g.strip()
            )
            req.keyword_plan_network = (
                client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH_AND_PARTNERS
            )
            resp = svc.generate_keyword_historical_metrics(request=req)

            out = ["Historical keyword metrics", ""]
            for r in resp.results:
                m = r.keyword_metrics
                if not m:
                    out.append(f"· {r.text}\n    no data")
                    continue
                out.append(
                    f"· {r.text}\n"
                    f"    {(m.avg_monthly_searches or 0):,}/mo   "
                    f"competition {m.competition.name if m.competition else 'UNKNOWN'}   "
                    f"index {m.competition_index or 0}"
                )
            return "\n".join(out)
        except GoogleAdsException as e:
            return _fmt_error(e)
        except Exception as e:  # noqa: BLE001
            return f"Error: {e}"

    @mcp.tool()
    def keyword_forecast(
        customer_id: str,
        keywords: str,
        max_cpc: float,
        daily_budget: float,
        match_type: str = "BROAD",
        currency_code: str = "INR",
        language_id: str = "1000",
        location_ids: str = "2356",
    ) -> str:
        """Forecast clicks, cost, conversions and CPC for a keyword set.

        Read-only. Answers "what would this cost and return" before the
        campaign is built.

        Args:
            customer_id: Target account.
            keywords: Comma-separated keywords to forecast.
            max_cpc: Max CPC bid in account currency, e.g. 1.50.
            daily_budget: Daily budget in account currency, e.g. 100.00.
            match_type: EXACT, PHRASE or BROAD. Defaults to BROAD.
            currency_code: ISO 4217, e.g. INR, EUR, USD.
            language_id: Language constant. 1000 = English, 1001 = German.
            location_ids: Comma-separated geo target constants. 2356 = India.
        """
        match_type = match_type.upper().strip()
        if match_type not in ("EXACT", "PHRASE", "BROAD"):
            return "match_type must be EXACT, PHRASE or BROAD."
        terms = [k.strip() for k in keywords.split(",") if k.strip()]
        if not terms:
            return "No keywords supplied."
        if max_cpc <= 0 or daily_budget <= 0:
            return "max_cpc and daily_budget must be greater than zero."

        try:
            client = get_client()
            svc = client.get_service("KeywordPlanIdeaService")
            gas = client.get_service("GoogleAdsService")

            req = client.get_type("GenerateKeywordForecastMetricsRequest")
            req.customer_id = _norm(customer_id)
            req.currency_code = currency_code

            cf = req.campaign
            cf.language_constants.append(gas.language_constant_path(language_id))
            for g in location_ids.split(","):
                if g.strip():
                    cf.geo_target_constants.append(
                        gas.geo_target_constant_path(g.strip())
                    )
            bs = cf.bidding_strategy.manual_cpc_bidding_strategy
            bs.max_cpc_bid_micros = int(round(max_cpc * 1_000_000))
            bs.daily_budget_micros = int(round(daily_budget * 1_000_000))

            ag = client.get_type("ForecastAdGroup")
            for term in terms:
                k = client.get_type("KeywordInfo")
                k.text = term
                k.match_type = client.enums.KeywordMatchTypeEnum[match_type]
                ag.keywords.append(k)
            cf.ad_groups.append(ag)

            resp = svc.generate_keyword_forecast_metrics(request=req)
            m = resp.campaign_forecast_metrics

            clicks = round(m.clicks or 0, 1)
            cost = _micros(m.cost_micros) or 0.0
            conv = round(m.conversions or 0, 1)
            cpc = _micros(m.average_cpc_micros)
            cpa = _micros(m.average_cpa_micros)

            dash = "—"
            cpc_s = cpc if cpc is not None else dash
            cpa_s = cpa if cpa is not None else dash
            return (
                f"Forecast — {len(terms)} keyword(s), {match_type}, "
                f"max CPC {max_cpc}, budget {daily_budget}/day\n\n"
                f"  clicks        {clicks:,}\n"
                f"  cost          {cost:,} {currency_code}\n"
                f"  conversions   {conv:,}\n"
                f"  average CPC   {cpc_s}\n"
                f"  average CPA   {cpa_s}\n\n"
                f"Google's estimates, not guarantees."
            )
        except GoogleAdsException as e:
            return _fmt_error(e)
        except Exception as e:  # noqa: BLE001
            return f"Error: {e}"

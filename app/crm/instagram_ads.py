"""Read Meta Ads Insights at Instagram ad and placement level (never mutate Meta)."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.crm.integrations import ProviderError, _numeric, _response

API_ID = re.compile(r"[0-9]{4,30}")
MAX_PAGES = 20


async def fetch_instagram(client, config: dict, credentials: dict, days: int) -> dict:
    token = credentials.get("access_token")
    if not token:
        raise ProviderError("Сохраните токен Meta с правом ads_read.")
    base = f"https://graph.facebook.com/{config['api_version']}/act_{config['ad_account_id']}"
    headers = {"Authorization": f"Bearer {token}"}
    account = await _response(
        await client.get(base, headers=headers, params={"fields": "id,name,currency,timezone_name"}),
        "Meta",
    )
    zone = account.get("timezone_name") or "UTC"
    try:
        until = datetime.now(ZoneInfo(zone)).date()
    except (ValueError, ZoneInfoNotFoundError):
        zone, until = "UTC", datetime.now(UTC).date()
    since = until - timedelta(days=days - 1)
    params = {
        "fields": "campaign_id,campaign_name,adset_id,adset_name,ad_id,ad_name,spend,impressions,inline_link_clicks",
        "breakdowns": "publisher_platform,platform_position",
        "level": "ad",
        "limit": "100",
        "time_range": json.dumps({"since": str(since), "until": str(until)}),
    }
    ads: dict[str, dict] = {}
    seen: set[tuple[str, str]] = set()
    cursors: set[str] = set()
    for _ in range(MAX_PAGES):
        payload = await _response(
            await client.get(f"{base}/insights", headers=headers, params=params), "Meta"
        )
        for row in payload["data"]:
            ad_id = str(row.get("ad_id", ""))
            if row.get("publisher_platform") != "instagram" or not API_ID.fullmatch(ad_id):
                continue
            position = str(row.get("platform_position") or "unknown")[:40]
            if (ad_id, position) in seen:
                continue
            seen.add((ad_id, position))
            ad = ads.setdefault(ad_id, {
                "id": ad_id, "name": str(row.get("ad_name", ""))[:300],
                "campaign_id": str(row.get("campaign_id", ""))[:30],
                "campaign_name": str(row.get("campaign_name", ""))[:300],
                "adset_id": str(row.get("adset_id", ""))[:30],
                "adset_name": str(row.get("adset_name", ""))[:300],
                "spend": Decimal(0), "impressions": 0, "link_clicks": 0, "placements": [],
            })
            spend = _numeric(row.get("spend"))
            impressions = int(_numeric(row.get("impressions")))
            clicks = int(_numeric(row.get("inline_link_clicks")))
            ad["spend"] += spend
            ad["impressions"] += impressions
            ad["link_clicks"] += clicks
            ad["placements"].append({
                "position": position, "spend": str(spend),
                "impressions": impressions, "link_clicks": clicks,
            })
        paging = payload.get("paging", {})
        after = paging.get("cursors", {}).get("after")
        if not paging.get("next"):
            truncated = False
            break
        if not isinstance(after, str) or not after or after in cursors or len(after) > 4096:
            truncated = True
            break
        cursors.add(after)
        # Never follow Meta's full next URL or log provider response bodies.
        params["after"] = after
    else:
        truncated = True
    ordered = sorted(ads.values(), key=lambda row: (-row["spend"], row["id"]))
    total = sum((row["spend"] for row in ordered), Decimal(0))
    campaigns: dict[str, dict] = {}
    for ad in ordered:
        campaign = campaigns.setdefault(ad["campaign_id"], {
            "id": ad["campaign_id"], "name": ad["campaign_name"], "spend": Decimal(0),
            "impressions": 0, "clicks": 0, "conversions": None,
        })
        campaign["spend"] += ad["spend"]
        campaign["impressions"] += ad["impressions"]
        campaign["clicks"] += ad["link_clicks"]
    for row in [*ordered, *campaigns.values()]:
        row["spend"] = str(row["spend"])
    return {
        "scope": "instagram", "account": str(account.get("name", ""))[:200],
        "currency": str(account.get("currency", ""))[:8], "timezone": zone,
        "since": str(since), "until": str(until), "truncated": truncated,
        "campaigns": list(campaigns.values()), "ads": ordered, "spend": str(total),
        "impressions": sum(row["impressions"] for row in ordered),
        "link_clicks": sum(row["link_clicks"] for row in ordered),
    }

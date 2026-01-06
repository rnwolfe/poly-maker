import ast
import json
import logging
from typing import Any, Dict, List, Optional

import pandas as pd

from poly_data.api_utils import ALL_SPORTS, GAMMA_HOST, US_ALLOWED_SPORTS, api_get

logger = logging.getLogger("gamma_client")


class GammaClient:
    def __init__(self, host: str = GAMMA_HOST):
        self.host = host.rstrip("/")

    def get_sports(self) -> List[Dict[str, Any]]:
        url = f"{self.host}/sports"
        data = api_get(url)
        return data if isinstance(data, list) else []

    def get_markets(
        self,
        active: bool = True,
        closed: bool = False,
        limit: int = 100,
        offset: int = 0,
        tag: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        url = f"{self.host}/markets"
        params: Dict[str, Any] = {
            "active": str(active).lower(),
            "closed": str(closed).lower(),
            "limit": limit,
            "offset": offset,
        }
        if tag:
            params["tag"] = tag
        data = api_get(url, params=params)
        return data if isinstance(data, list) else []

    def get_market(self, market_id: str) -> Dict[str, Any]:
        url = f"{self.host}/markets/{market_id}"
        data = api_get(url)
        return data if isinstance(data, dict) else {}

    def get_events(
        self,
        active: bool = True,
        closed: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        url = f"{self.host}/events"
        params: Dict[str, Any] = {
            "active": str(active).lower(),
            "closed": str(closed).lower(),
            "limit": limit,
            "offset": offset,
        }
        data = api_get(url, params=params)
        return data if isinstance(data, list) else []

    def get_sports_events(
        self, sport: str, active: bool = True, limit: int = 100, offset: int = 0
    ) -> List[Dict[str, Any]]:
        url = f"{self.host}/events"
        params: Dict[str, Any] = {
            "sport": sport,
            "active": str(active).lower(),
            "limit": limit,
            "offset": offset,
        }
        data = api_get(url, params=params)
        return data if isinstance(data, list) else []

    def search_markets(self, query: str, limit: int = 50) -> List[Dict[str, Any]]:
        url = f"{self.host}/search"
        params = {"q": query, "limit": limit}
        data = api_get(url, params=params)
        return data if isinstance(data, list) else []


def fetch_sports_markets(
    sports: Optional[List[str]] = None, us_only: bool = True
) -> pd.DataFrame:
    if sports is None:
        sports = US_ALLOWED_SPORTS if us_only else ALL_SPORTS

    sports_set = {s.lower() for s in sports}

    def detect_sport(event_slug: str, event_title: str) -> Optional[str]:
        slug = (event_slug or "").lower()
        for sport in sports_set:
            if slug.startswith(f"{sport}-"):
                return sport

        title = (event_title or "").lower()
        if ":" in title:
            prefix = title.split(":", 1)[0].strip()
            if prefix in sports_set:
                return prefix

        return None

    client = GammaClient()
    all_markets: List[Dict[str, Any]] = []

    offset = 0
    limit = 200
    max_pages = 25

    for _ in range(max_pages):
        events = client.get_events(active=True, limit=limit, offset=offset)
        if not events:
            break

        for event in events:
            detected_sport = detect_sport(event.get("slug", ""), event.get("title", ""))
            if not detected_sport:
                continue

            for market in event.get("markets", []):
                market_row = dict(market)
                market_row["sport"] = detected_sport
                market_row["event_title"] = event.get("title", "")
                all_markets.append(market_row)

        if len(events) < limit:
            break
        offset += limit

    if not all_markets:
        logger.warning("No sports markets found")
        return pd.DataFrame()

    df = pd.DataFrame(all_markets)
    logger.info(f"Found {len(df)} sports markets")
    return df


def _parse_list_field(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value

    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else []
        except Exception:
            pass

        try:
            parsed = ast.literal_eval(value)
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []

    return []


def get_market_for_trading(market_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if hasattr(market_data, "to_dict"):
        market_data = market_data.to_dict()

    clob_token_ids = _parse_list_field(market_data.get("clobTokenIds"))
    clob_token_ids = [str(t) for t in clob_token_ids]

    outcomes = _parse_list_field(market_data.get("outcomes"))
    if not outcomes:
        outcomes = ["Yes", "No"]
    outcomes = [str(o) for o in outcomes]

    if len(clob_token_ids) < 2:
        return None

    neg_risk_raw = market_data.get("negRisk", False)
    if isinstance(neg_risk_raw, bool):
        neg_risk = neg_risk_raw
    else:
        neg_risk = str(neg_risk_raw).strip().lower() in {"1", "true", "yes"}

    return {
        "question": market_data.get("question")
        or market_data.get("groupItemTitle", ""),
        "condition_id": market_data.get("conditionId")
        or market_data.get("condition_id", ""),
        "token1": clob_token_ids[0],
        "token2": clob_token_ids[1],
        "answer1": outcomes[0] if len(outcomes) > 0 else "Yes",
        "answer2": outcomes[1] if len(outcomes) > 1 else "No",
        "neg_risk": str(neg_risk).upper(),
        "min_size": market_data.get("rewardsMinSize", 1),
        "tick_size": market_data.get("minimumTickSize", 0.01),
        "max_spread": market_data.get("rewardsMaxSpread", 2.0),
        "market_slug": market_data.get("slug", ""),
        "sport": market_data.get("sport", ""),
    }

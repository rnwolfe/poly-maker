#!/usr/bin/env python3
"""
End-to-end test script for Polymarket trading with sports markets.

This script tests the full trading flow:
1. Checks API connectivity and geoblock status
2. Fetches sports markets from Gamma API
3. Places a $1 test order
4. Monitors for fill
5. Closes the position

SAFETY: This script enforces a $1 maximum trade size.
"""

import os
import sys
import time
import logging
from typing import Any, cast

import pandas as pd
from dotenv import load_dotenv

from poly_data.polymarket_client import PolymarketClient
from poly_data.gamma_client import (
    GammaClient,
    fetch_sports_markets,
    get_market_for_trading,
)
from poly_data.api_utils import check_geoblock
import poly_data.CONSTANTS as CONSTANTS

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("test_trade")

MAX_TEST_SIZE = 1.0
DRY_RUN = os.getenv("DRY_RUN", "0") == "1"


def check_environment() -> bool:
    load_dotenv()

    required_vars = ["PK", "BROWSER_ADDRESS"]
    missing = [v for v in required_vars if not os.getenv(v)]
    if missing:
        logger.error(f"Missing required environment variables: {missing}")
        logger.error("Please set them in your .env file")
        return False

    return True


def check_api_access() -> None:
    logger.info("Checking API access...")

    geo = check_geoblock()
    logger.info(
        f"Geoblock check: IP={geo.get('ip')}, Country={geo.get('country')}, Blocked={geo.get('blocked')}"
    )

    if geo.get("blocked", True):
        logger.warning("API access is blocked from your location")
        logger.warning("Sports markets may still be accessible - continuing with test")


def find_test_candidates(sports_only: bool) -> list[dict[str, Any]]:
    gamma = GammaClient()

    if sports_only:
        sports = gamma.get_sports()
        logger.info(f"Found {len(sports)} sports categories")

        markets_df: pd.DataFrame = fetch_sports_markets(us_only=True)
        if markets_df.empty:
            return []

        filtered: pd.DataFrame = markets_df
        if "enableOrderBook" in filtered.columns:
            filtered = filtered[filtered["enableOrderBook"] == True]
        if "acceptingOrders" in filtered.columns:
            filtered = filtered[filtered["acceptingOrders"] == True]
        if "active" in filtered.columns:
            filtered = filtered[filtered["active"] == True]
        if "closed" in filtered.columns:
            filtered = filtered[filtered["closed"] == False]
        if "clobTokenIds" in filtered.columns:
            filtered = filtered[filtered["clobTokenIds"].notna()]

        sample_size = min(500, len(filtered))
        return filtered.head(sample_size).to_dict(orient="records")

    markets = gamma.get_markets(active=True, limit=75)
    return markets if isinstance(markets, list) else []


def require_confirmation() -> bool:
    if os.getenv("REQUIRE_CONFIRMATION", "1") != "1":
        return True

    if not sys.stdin.isatty():
        logger.info("Non-interactive session; skipping test trade")
        return False

    logger.info("Type 'TRADE' to proceed or anything else to cancel:")
    confirmation = input().strip()
    if confirmation != "TRADE":
        logger.info("Trade cancelled by user")
        return False

    return True


def run_test_trade(candidates: list[dict[str, Any]], auto_close: bool) -> bool:
    logger.info("Initializing Polymarket client...")
    try:
        client = PolymarketClient()
    except Exception as e:
        logger.error(f"Failed to initialize client: {e}")
        return False

    for candidate in candidates:
        trading_market = get_market_for_trading(candidate)
        if not trading_market:
            continue

        token = trading_market["token1"]
        condition_id = trading_market["condition_id"]
        question = trading_market.get("question", "Unknown")
        neg_risk = trading_market.get("neg_risk", "FALSE") == "TRUE"

        try:
            bids_df, asks_df = client.get_order_book(str(token))
            if asks_df.empty:
                continue
        except Exception as e:
            if "No orderbook exists" in str(e):
                continue
            logger.error(f"Failed to get order book: {e}")
            return False

        asks_df = asks_df.sort_values("price")
        best_ask = float(asks_df.iloc[0]["price"])

        size = MAX_TEST_SIZE
        price = best_ask

        logger.info(f"Test market: {question}")
        logger.info(f"Token: {token}")
        logger.info(f"Condition ID: {condition_id}")
        logger.info(f"Neg Risk: {neg_risk}")

        logger.info(f"\n{'=' * 50}")
        logger.info("TEST TRADE SUMMARY")
        logger.info(f"{'=' * 50}")
        logger.info(f"Market: {question}")
        logger.info("Action: BUY")
        logger.info(f"Size: ${size}")
        logger.info(f"Price: {price}")
        logger.info(f"Neg Risk: {neg_risk}")
        logger.info(f"Auto-close: {auto_close}")
        logger.info(f"{'=' * 50}\n")

        if DRY_RUN:
            logger.info("DRY_RUN=1: Skipping order placement")
            return True

        if not require_confirmation():
            return True

        logger.info("Placing order...")
        try:
            resp = client.create_order(str(token), "BUY", price, size, neg_risk)
            logger.info(f"Order response: {resp}")

            error = resp.get("error") if isinstance(resp, dict) else None
            if error:
                logger.error(f"Order failed: {error}")
                return False
        except Exception as e:
            logger.error(f"Failed to place order: {e}")
            return False

        if not auto_close:
            logger.info("Auto-close disabled, test complete")
            return True

        wait_seconds = int(os.getenv("AUTO_CLOSE_WAIT_S", "60"))
        poll_seconds = int(os.getenv("AUTO_CLOSE_POLL_S", "5"))

        logger.info(f"Waiting up to {wait_seconds}s for fill...")

        filled_size = 0.0
        start_time = time.time()

        while time.time() - start_time < wait_seconds:
            try:
                _, shares = client.get_position(int(token))
                filled_size = float(shares)
                logger.info(f"Current position: {filled_size} shares")
                if filled_size > 0:
                    break
            except Exception as e:
                logger.warning(f"Position check failed: {e}")

            time.sleep(poll_seconds)

        if filled_size <= 0:
            logger.warning("No filled position detected - order may not have filled")
            logger.info("Cancelling any open orders...")
            try:
                client.cancel_all_asset(str(token))
            except Exception:
                pass
            return True

        logger.info(f"Position filled: {filled_size} shares")
        logger.info("Closing position...")

        try:
            bids_df, _ = client.get_order_book(str(token))
            if bids_df.empty:
                logger.error("No bids in order book - cannot close position")
                return False

            bids_df = bids_df.sort_values("price", ascending=False)
            best_bid = float(bids_df.iloc[0]["price"])

            logger.info(f"Closing at best bid: {best_bid}")
            close_resp = client.create_order(
                str(token), "SELL", best_bid, filled_size, neg_risk
            )
            logger.info(f"Close order response: {close_resp}")
        except Exception as e:
            logger.error(f"Failed to close position: {e}")
            return False

        logger.info("Test trade complete!")
        return True

    logger.error("No candidate market had a usable order book")
    return False


def main() -> None:
    logger.info("=" * 60)
    logger.info("Polymarket Sports Market Trading Test")
    logger.info("=" * 60)

    if not check_environment():
        sys.exit(1)

    check_api_access()

    logger.info("Fetching available markets...")
    candidates = find_test_candidates(sports_only=CONSTANTS.ENABLE_SPORTS_MARKETS)
    if not candidates:
        logger.error("No suitable test market found")
        sys.exit(1)

    auto_close = os.getenv("AUTO_CLOSE", "1") == "1"
    success = run_test_trade(candidates, auto_close=auto_close)

    if success:
        logger.info("\n✓ Test completed successfully!")
        sys.exit(0)

    logger.error("\n✗ Test failed!")
    sys.exit(1)


if __name__ == "__main__":
    main()

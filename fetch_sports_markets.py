#!/usr/bin/env python3
"""
Fetch and display available sports markets from Polymarket.

This script connects to the Gamma API to discover sports markets
that are available for trading in the US.
"""

import sys
import logging
from dotenv import load_dotenv

from poly_data.gamma_client import GammaClient, fetch_sports_markets
from poly_data.api_utils import check_geoblock, US_ALLOWED_SPORTS

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("fetch_sports")


def main():
    load_dotenv()

    logger.info("Checking API access...")
    geo = check_geoblock()
    logger.info(
        f"IP: {geo.get('ip')}, Country: {geo.get('country')}, Blocked: {geo.get('blocked')}"
    )

    logger.info("\nFetching sports categories...")
    gamma = GammaClient()

    try:
        sports = gamma.get_sports()
        logger.info(f"Found {len(sports)} sports categories:")

        for sport in sports[:20]:
            sport_code = sport.get("sport", "unknown")
            us_available = "✓ US" if sport_code in US_ALLOWED_SPORTS else ""
            logger.info(f"  - {sport_code}: {us_available}")

    except Exception as e:
        logger.error(f"Failed to fetch sports: {e}")
        sys.exit(1)

    logger.info("\nFetching US sports markets...")

    try:
        markets_df = fetch_sports_markets(us_only=True)

        if markets_df.empty:
            logger.warning("No US sports markets found")
        else:
            logger.info(f"\nFound {len(markets_df)} US sports markets:")

            for _, market in markets_df.head(10).iterrows():
                question = str(market.get("question") or "Unknown")[:60]
                sport = str(market.get("sport") or "unknown")
                logger.info(f"  [{sport}] {question}...")

    except Exception as e:
        logger.error(f"Failed to fetch markets: {e}")
        sys.exit(1)

    logger.info("\nDone!")


if __name__ == "__main__":
    main()

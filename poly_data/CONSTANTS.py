import os

MIN_MERGE_SIZE = 20

MAX_TRADE_SIZE = float(os.getenv("MAX_TRADE_SIZE", "10"))
MAX_POSITION_SIZE = float(os.getenv("MAX_POSITION_SIZE", "100"))
MAX_TOTAL_EXPOSURE = float(os.getenv("MAX_TOTAL_EXPOSURE", "500"))

TEST_MODE = os.getenv("TEST_MODE", "0") == "1"
TEST_TRADE_SIZE = 1.0

ENABLE_SPORTS_MARKETS = os.getenv("ENABLE_SPORTS_MARKETS", "1") == "1"
US_SPORTS_ONLY = os.getenv("US_SPORTS_ONLY", "1") == "1"

REQUEST_TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", "30"))
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))

STOP_LOSS_ENABLED = os.getenv("STOP_LOSS_ENABLED", "1") == "1"
AUTO_CANCEL_ON_ERROR = os.getenv("AUTO_CANCEL_ON_ERROR", "1") == "1"

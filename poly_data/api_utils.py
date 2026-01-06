"""
API utilities for robust Polymarket API interaction.

This module provides:
- Rate limiting with exponential backoff
- Proper User-Agent headers to avoid Cloudflare blocks
- Request timeouts
- Comprehensive error handling
- Geoblock checking
"""

import time
import random
import logging
from functools import wraps
from typing import Optional, Dict, Any, Callable, Union, List
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Configure logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("poly_api")

# API Endpoints
CLOB_HOST = "https://clob.polymarket.com"
GAMMA_HOST = "https://gamma-api.polymarket.com"
DATA_API_HOST = "https://data-api.polymarket.com"
GEOBLOCK_URL = "https://polymarket.com/api/geoblock"

# Default headers to avoid Cloudflare detection
DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Connection": "keep-alive",
}

# Rate limiting configuration (based on official docs)
RATE_LIMITS = {
    "default": {"requests": 100, "period": 10},  # 100 req/10s
    "order": {"requests": 60, "period": 60},  # 60 req/min sustained
    "book": {"requests": 150, "period": 10},  # 150 req/10s
    "gamma": {"requests": 400, "period": 10},  # 400 req/10s
    "data_api": {"requests": 100, "period": 10},  # 100 req/10s
}

# Request timeouts (in seconds)
DEFAULT_TIMEOUT = 30
CONNECT_TIMEOUT = 10


class RateLimiter:
    """Simple rate limiter using token bucket algorithm."""

    def __init__(self, requests_per_period: int = 100, period: float = 10.0):
        self.requests_per_period = requests_per_period
        self.period = period
        self.tokens = requests_per_period
        self.last_update = time.time()

    def acquire(self) -> float:
        """
        Acquire a token. Returns the time to wait before proceeding.
        """
        now = time.time()
        elapsed = now - self.last_update

        # Refill tokens
        self.tokens = min(
            self.requests_per_period,
            self.tokens + (elapsed / self.period) * self.requests_per_period,
        )
        self.last_update = now

        if self.tokens >= 1:
            self.tokens -= 1
            return 0
        else:
            # Calculate wait time
            wait_time = (1 - self.tokens) * (self.period / self.requests_per_period)
            return wait_time


# Global rate limiters
_rate_limiters: Dict[str, RateLimiter] = {}


def get_rate_limiter(endpoint_type: str = "default") -> RateLimiter:
    """Get or create a rate limiter for the given endpoint type."""
    if endpoint_type not in _rate_limiters:
        config = RATE_LIMITS.get(endpoint_type, RATE_LIMITS["default"])
        _rate_limiters[endpoint_type] = RateLimiter(
            requests_per_period=config["requests"], period=config["period"]
        )
    return _rate_limiters[endpoint_type]


def create_session(
    max_retries: int = 3, backoff_factor: float = 0.5
) -> requests.Session:
    """
    Create a requests session with retry logic and proper headers.

    Args:
        max_retries: Maximum number of retries for failed requests
        backoff_factor: Backoff factor for exponential backoff

    Returns:
        Configured requests.Session
    """
    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)

    # Configure retry strategy
    retry_strategy = Retry(
        total=max_retries,
        backoff_factor=backoff_factor,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["HEAD", "GET", "OPTIONS", "POST", "DELETE"],
        raise_on_status=False,
    )

    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("https://", adapter)
    session.mount("http://", adapter)

    return session


# Global session
_session: Optional[requests.Session] = None


def get_session() -> requests.Session:
    """Get or create the global session."""
    global _session
    if _session is None:
        _session = create_session()
    return _session


def with_rate_limit(endpoint_type: str = "default"):
    """Decorator to apply rate limiting to a function."""

    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs):
            limiter = get_rate_limiter(endpoint_type)
            wait_time = limiter.acquire()
            if wait_time > 0:
                logger.debug(f"Rate limiting: waiting {wait_time:.2f}s")
                time.sleep(wait_time)
            return func(*args, **kwargs)

        return wrapper

    return decorator


def with_retry(
    max_retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 60.0,
    exponential_base: float = 2.0,
    jitter: bool = True,
):
    """
    Decorator to add retry logic with exponential backoff.

    Args:
        max_retries: Maximum number of retry attempts
        base_delay: Initial delay between retries in seconds
        max_delay: Maximum delay between retries
        exponential_base: Base for exponential backoff
        jitter: Whether to add random jitter to delays
    """

    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs):
            last_exception = None

            for attempt in range(max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except (requests.exceptions.RequestException, Exception) as e:
                    last_exception = e

                    if attempt == max_retries:
                        logger.error(
                            f"All {max_retries + 1} attempts failed for {func.__name__}"
                        )
                        raise

                    # Calculate delay with exponential backoff
                    delay = min(base_delay * (exponential_base**attempt), max_delay)

                    # Add jitter
                    if jitter:
                        delay = delay * (0.5 + random.random())

                    logger.warning(
                        f"Attempt {attempt + 1}/{max_retries + 1} failed for {func.__name__}: {e}. "
                        f"Retrying in {delay:.2f}s"
                    )
                    time.sleep(delay)

            if last_exception is not None:
                raise last_exception
            raise RuntimeError(f"Retry failed for {func.__name__} without exception")

        return wrapper

    return decorator


class APIError(Exception):
    """Base exception for API errors."""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        response: Optional[Any] = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.response = response


class GeoblockError(APIError):
    """Raised when request is blocked due to geographic restrictions."""

    pass


class RateLimitError(APIError):
    """Raised when rate limit is exceeded."""

    pass


class CloudflareError(APIError):
    """Raised when Cloudflare blocks the request."""

    pass


def check_response(response: requests.Response) -> Any:
    """
    Check response for errors and parse JSON.

    Args:
        response: The response object

    Returns:
        Parsed JSON response

    Raises:
        Various API errors based on response status
    """
    # Check for Cloudflare block (HTML response instead of JSON)
    content_type = response.headers.get("Content-Type", "")
    if "text/html" in content_type and response.status_code in [403, 503]:
        raise CloudflareError(
            "Request blocked by Cloudflare. Consider using a different IP or proxy.",
            status_code=response.status_code,
        )

    # Check for rate limiting
    if response.status_code == 429:
        retry_after = response.headers.get("Retry-After", 60)
        raise RateLimitError(
            f"Rate limit exceeded. Retry after {retry_after} seconds.", status_code=429
        )

    # Check for geographic restriction
    if response.status_code == 403:
        raise GeoblockError(
            "Request blocked due to geographic restrictions.", status_code=403
        )

    # Check for other errors
    if response.status_code >= 400:
        try:
            error_data = response.json()
        except:
            error_data = response.text
        raise APIError(
            f"API error: {response.status_code}",
            status_code=response.status_code,
            response=error_data,
        )

    try:
        return response.json()
    except:
        return {"text": response.text}


@with_retry(max_retries=3)
@with_rate_limit("default")
def api_get(
    url: str,
    params: Optional[Dict] = None,
    headers: Optional[Dict] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> Any:
    """
    Make a GET request with rate limiting and retry logic.

    Args:
        url: The URL to request
        params: Query parameters
        headers: Additional headers
        timeout: Request timeout in seconds

    Returns:
        Parsed JSON response
    """
    session = get_session()

    # Merge headers
    request_headers = DEFAULT_HEADERS.copy()
    if headers:
        request_headers.update(headers)

    response = session.get(
        url, params=params, headers=request_headers, timeout=(CONNECT_TIMEOUT, timeout)
    )

    return check_response(response)


@with_retry(max_retries=3)
@with_rate_limit("default")
def api_post(
    url: str,
    data: Optional[Dict] = None,
    json_data: Optional[Dict] = None,
    headers: Optional[Dict] = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> Any:
    """
    Make a POST request with rate limiting and retry logic.

    Args:
        url: The URL to request
        data: Form data
        json_data: JSON data
        headers: Additional headers
        timeout: Request timeout in seconds

    Returns:
        Parsed JSON response
    """
    session = get_session()

    # Merge headers
    request_headers = DEFAULT_HEADERS.copy()
    if headers:
        request_headers.update(headers)

    response = session.post(
        url,
        data=data,
        json=json_data,
        headers=request_headers,
        timeout=(CONNECT_TIMEOUT, timeout),
    )

    return check_response(response)


def check_geoblock() -> Dict[str, Any]:
    """
    Check if the current IP is geoblocked.

    Returns:
        Dict with 'blocked', 'ip', 'country', 'region' keys

    Raises:
        APIError on request failure
    """
    try:
        response = get_session().get(
            GEOBLOCK_URL,
            headers=DEFAULT_HEADERS,
            timeout=(CONNECT_TIMEOUT, DEFAULT_TIMEOUT),
        )
        return response.json()
    except Exception as e:
        logger.error(f"Failed to check geoblock status: {e}")
        # Return a safe default indicating potential block
        return {
            "blocked": True,
            "ip": "unknown",
            "country": "unknown",
            "region": "unknown",
            "error": str(e),
        }


def verify_api_access() -> bool:
    """
    Verify that API access is available (not geoblocked).

    Returns:
        True if access is available, False otherwise
    """
    geo = check_geoblock()

    if geo.get("blocked", True):
        logger.error(
            f"API access blocked. IP: {geo.get('ip', 'unknown')}, "
            f"Country: {geo.get('country', 'unknown')}, "
            f"Region: {geo.get('region', 'unknown')}"
        )
        return False

    logger.info(
        f"API access verified. IP: {geo.get('ip', 'unknown')}, "
        f"Country: {geo.get('country', 'unknown')}"
    )
    return True


# Sports market types available for US users
US_ALLOWED_SPORTS = [
    "nfl",
    "nba",
    "mlb",
    "nhl",
    "mls",
    "wnba",
    "ncaab",
    "cfb",
    "cbb",
    "cwbb",  # College sports
    "mma",  # UFC/MMA
]

# Full list of all sports from Gamma API
ALL_SPORTS = [
    "nfl",
    "nba",
    "mlb",
    "nhl",
    "mls",
    "wnba",
    "mma",
    "ncaab",
    "cfb",
    "cbb",
    "cwbb",  # College
    "epl",
    "lal",
    "bun",
    "sea",
    "fl1",  # European soccer
    "ucl",
    "uel",
    "col",  # UEFA competitions
    "ipl",
    "odi",
    "t20",
    "test",  # Cricket
    "atp",
    "wta",  # Tennis
    "cs2",
    "dota2",
    "lol",
    "val",  # Esports
]

"""HTTP helpers with bounded retries and user-safe error messages."""

from __future__ import annotations

import time
from typing import Any

import requests

from waterbid.config import USER_AGENT

DEFAULT_TIMEOUT = 45
MAX_RETRY_WAIT_SECONDS = 5
RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class SourceError(RuntimeError):
    """A data source could not be reached or returned unusable data.

    The message never includes request parameters, so API keys cannot leak
    into the interface or logs.
    """

    def __init__(self, source: str, message: str, status: int | None = None):
        super().__init__(f"{source}: {message}")
        self.source = source
        self.status = status


_session: requests.Session | None = None


def session() -> requests.Session:
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    return _session


def request_json(source: str, method: str, url: str, *, params: dict | None = None,
                 json_body: dict | None = None, timeout: int = DEFAULT_TIMEOUT,
                 attempts: int = 2) -> Any:
    """Send a request and decode JSON, retrying transient failures once.

    Rate-limit responses are retried only when the server asks for a short
    wait, so a scheduled job never hammers an API that is throttling it.
    """
    last_error = SourceError(source, "no request was made.")
    for attempt in range(attempts):
        wait = 1.5
        try:
            response = session().request(method, url, params=params, json=json_body, timeout=timeout)
        except requests.Timeout:
            last_error = SourceError(source, "the request timed out.")
        except requests.RequestException:
            last_error = SourceError(source, "the service could not be reached.")
        else:
            if response.ok:
                try:
                    return response.json()
                except ValueError:
                    raise SourceError(source, "the response was not valid JSON.", response.status_code) from None

            last_error = _error_for(source, response)
            if response.status_code not in RETRYABLE_STATUS:
                raise last_error
            requested_wait = _retry_after_seconds(response)
            if response.status_code == 429 and requested_wait is None:
                raise last_error
            if requested_wait is not None:
                if requested_wait > MAX_RETRY_WAIT_SECONDS:
                    raise last_error
                wait = max(requested_wait, 0)

        if attempt + 1 < attempts:
            time.sleep(wait)

    raise last_error


def get_json(source: str, url: str, params: dict | None = None, **kwargs) -> Any:
    return request_json(source, "GET", url, params=params, **kwargs)


def post_json(source: str, url: str, body: dict, **kwargs) -> Any:
    return request_json(source, "POST", url, json_body=body, **kwargs)


def _error_for(source: str, response: requests.Response) -> SourceError:
    code = response.status_code
    if code == 429:
        hint = response.headers.get("Retry-After")
        message = "rate limit reached (HTTP 429)." + (f" Retry after {hint}." if hint else " Try again later.")
    elif code in (401, 403):
        message = f"access was refused (HTTP {code}). Check the API key."
    elif code == 404:
        message = "the requested record was not found (HTTP 404)."
    else:
        message = f"the service returned HTTP {code}."
    return SourceError(source, message, code)


def _retry_after_seconds(response: requests.Response) -> float | None:
    try:
        return float(response.headers.get("Retry-After", ""))
    except ValueError:
        return None

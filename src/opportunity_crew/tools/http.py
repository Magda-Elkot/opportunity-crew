"""Small HTTP wrapper. Tests pass an httpx.MockTransport, so no test touches the network."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx

USER_AGENT = "opportunity-crew/0.1 (+personal job search tool)"


@dataclass(frozen=True)
class HttpResult:
    status: int
    """HTTP status, or 0 when the request failed before a response."""
    data: Any = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == 200 and self.error is None


class Http:
    def __init__(self, client: httpx.Client | None = None, timeout: float = 20.0) -> None:
        self._client = client or httpx.Client(
            timeout=timeout, headers={"User-Agent": USER_AGENT}, follow_redirects=True
        )

    def close(self) -> None:
        self._client.close()

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> HttpResult:
        return self._send("GET", url, params=params)

    def post_json(
        self, url: str, body: dict[str, Any], headers: dict[str, str] | None = None
    ) -> HttpResult:
        return self._send("POST", url, json=body, headers=headers)

    def _send(self, method: str, url: str, **kwargs: Any) -> HttpResult:
        try:
            resp = self._client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            return HttpResult(0, error=f"{type(exc).__name__}: {exc}")
        try:
            data = resp.json()
        except (json.JSONDecodeError, ValueError):
            data = None
        if resp.status_code != 200:
            return HttpResult(resp.status_code, data, error=f"HTTP {resp.status_code}")
        if data is None:
            return HttpResult(resp.status_code, error="response is not JSON")
        return HttpResult(resp.status_code, data)

"""Automatic ISP detection via public IP metadata services."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from netupgrader import __version__
from netupgrader.config import find_isp_entry


_ASN_PREFIX_RE = re.compile(r"^\s*AS\d+\s*(?:[-:]\s*)?", re.IGNORECASE)
_USER_AGENT = f"NetUpgrader/{__version__}"


class ISPDetectionError(RuntimeError):
    """Raised when automatic ISP detection fails across all providers."""


@dataclass
class ISPDetection:
    """Detected ISP and public IP metadata."""

    ip: str
    raw_org: str
    provider_name: str
    suggested_email: str
    country: str
    city: str = ""
    region: str = ""
    source: str = "ipinfo.io"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ip": self.ip,
            "raw_org": self.raw_org,
            "provider_name": self.provider_name,
            "suggested_email": self.suggested_email,
            "country": self.country,
            "city": self.city,
            "region": self.region,
            "source": self.source,
        }


def clean_provider_name(raw_org: str) -> str:
    """Strip leading ASN prefixes and normalize known ISP names.

    Examples:
        ``"AS7922 Comcast Cable Communications, LLC"`` -> ``"Comcast / Xfinity"``
        ``"AS12345 Regional Fiber Co."`` -> ``"Regional Fiber Co."``
    """
    if not raw_org or not isinstance(raw_org, str):
        return ""
    stripped = _ASN_PREFIX_RE.sub("", raw_org).strip()
    stripped = re.sub(r"\s+", " ", stripped)
    if not stripped:
        return ""

    entry = find_isp_entry(stripped)
    if entry is not None:
        return str(entry["name"])
    return stripped


def _fetch_json(url: str, timeout: float) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object from {url}")
    return data


def _build_detection(
    *,
    ip: str,
    raw_org: str,
    country: str,
    city: str,
    region: str,
    source: str,
) -> ISPDetection:
    provider_name = clean_provider_name(raw_org)
    entry = find_isp_entry(provider_name) or find_isp_entry(raw_org)
    suggested_email = str(entry["support_email"]) if entry else ""
    resolved_country = country.strip().upper() if country else ""
    if not resolved_country and entry:
        resolved_country = str(entry.get("country", ""))
    return ISPDetection(
        ip=ip.strip(),
        raw_org=raw_org.strip(),
        provider_name=provider_name,
        suggested_email=suggested_email,
        country=resolved_country,
        city=city.strip(),
        region=region.strip(),
        source=source,
    )


def _detect_via_ipinfo(timeout: float) -> ISPDetection:
    data = _fetch_json("https://ipinfo.io/json", timeout=timeout)
    if data.get("error"):
        raise ValueError(f"ipinfo.io error: {data['error']}")
    ip = str(data.get("ip", "") or "")
    raw_org = str(data.get("org", "") or "")
    if not ip and not raw_org:
        raise ValueError("ipinfo.io response missing ip and org")
    return _build_detection(
        ip=ip,
        raw_org=raw_org,
        country=str(data.get("country", "") or ""),
        city=str(data.get("city", "") or ""),
        region=str(data.get("region", "") or ""),
        source="ipinfo.io",
    )


def _detect_via_ipapi(timeout: float) -> ISPDetection:
    data = _fetch_json("http://ip-api.com/json", timeout=timeout)
    if str(data.get("status", "")).lower() == "fail":
        raise ValueError(f"ip-api.com failed: {data.get('message', 'unknown error')}")
    ip = str(data.get("query", "") or "")
    raw_org = str(data.get("isp") or data.get("org") or data.get("as") or "")
    if not ip and not raw_org:
        raise ValueError("ip-api.com response missing query and isp")
    return _build_detection(
        ip=ip,
        raw_org=raw_org,
        country=str(data.get("countryCode") or data.get("country") or ""),
        city=str(data.get("city", "") or ""),
        region=str(data.get("regionName") or data.get("region") or ""),
        source="ip-api.com",
    )


def detect_isp(timeout: float = 6.0) -> ISPDetection:
    """Detect the current public IP and ISP using ipinfo.io with ip-api.com fallback."""
    errors: list[str] = []
    for name, fn in (("ipinfo.io", _detect_via_ipinfo), ("ip-api.com", _detect_via_ipapi)):
        try:
            return fn(timeout)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"{name}: {exc}")
    raise ISPDetectionError("Unable to detect ISP automatically (" + "; ".join(errors) + ")")


def detect_isp_safe(timeout: float = 6.0) -> ISPDetection | None:
    """Detect ISP safely, returning ``None`` instead of raising on errors."""
    try:
        return detect_isp(timeout=timeout)
    except Exception:
        return None

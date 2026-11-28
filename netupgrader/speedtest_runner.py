"""Speed test execution with busy-network guard and pure-Python Cloudflare fallback."""

from __future__ import annotations

import statistics
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from netupgrader import __version__
from netupgrader.config import Config
from netupgrader.network import detect_connection_type, is_network_busy


_USER_AGENT = f"NetUpgrader/{__version__}"
_CF_BASE = "https://speed.cloudflare.com"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "y"}
    return False


def _parse_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@dataclass
class SpeedTestResult:
    """A single recorded speed test measurement (or skipped busy-network entry)."""

    timestamp: str
    download_mbps: float
    upload_mbps: float
    ping_ms: float
    server_name: str
    connection_type: str
    skipped: bool = False
    skip_reason: str = ""
    busy_mbps: float = 0.0
    engine: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": str(self.timestamp),
            "download_mbps": round(float(self.download_mbps), 2),
            "upload_mbps": round(float(self.upload_mbps), 2),
            "ping_ms": round(float(self.ping_ms), 2),
            "server_name": str(self.server_name),
            "connection_type": str(self.connection_type),
            "skipped": bool(self.skipped),
            "skip_reason": str(self.skip_reason),
            "busy_mbps": round(float(self.busy_mbps), 2),
            "engine": str(self.engine),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SpeedTestResult":
        return cls(
            timestamp=str(d.get("timestamp", "") or ""),
            download_mbps=_parse_float(d.get("download_mbps"), 0.0),
            upload_mbps=_parse_float(d.get("upload_mbps"), 0.0),
            ping_ms=_parse_float(d.get("ping_ms"), 0.0),
            server_name=str(d.get("server_name", "") or ""),
            connection_type=str(d.get("connection_type", "unknown") or "unknown"),
            skipped=_parse_bool(d.get("skipped", False)),
            skip_reason=str(d.get("skip_reason", "") or ""),
            busy_mbps=_parse_float(d.get("busy_mbps"), 0.0),
            engine=str(d.get("engine", "") or ""),
        )


def _run_speedtest_lib() -> tuple[float, float, float, str, str]:
    """Run speed test using the optional ``speedtest-cli`` Python module."""
    import speedtest  # type: ignore[import-not-found]

    st = speedtest.Speedtest(secure=True)
    best = st.get_best_server()
    download_bps = float(st.download())
    upload_bps = float(st.upload())
    ping_ms = float(getattr(st.results, "ping", best.get("latency", 0.0)))

    sponsor = str(best.get("sponsor", "") or "").strip()
    city = str(best.get("name", "") or "").strip()
    country = str(best.get("country", "") or "").strip()
    parts = [p for p in (sponsor, city, country) if p]
    server_name = ", ".join(parts) if parts else "Speedtest.net"

    return (
        round(download_bps / 1_000_000.0, 2),
        round(upload_bps / 1_000_000.0, 2),
        round(ping_ms, 2),
        server_name,
        "speedtest-cli",
    )


def _extract_cloudflare_server_name(headers: Any) -> str:
    """Extract Cloudflare edge location label from HTTP response headers."""
    if headers is None:
        return "Cloudflare Edge"
    try:
        city = headers.get("cf-meta-city")
        colo = headers.get("cf-meta-colo")
        if city and colo:
            return f"Cloudflare ({city}, {colo})"
        if colo:
            return f"Cloudflare ({colo})"
        cf_ray = headers.get("cf-ray") or headers.get("CF-Ray")
        if cf_ray and "-" in str(cf_ray):
            pop = str(cf_ray).rsplit("-", 1)[-1].strip()
            if pop:
                return f"Cloudflare ({pop})"
    except Exception:
        pass
    return "Cloudflare Edge"


def _run_cloudflare_speedtest(
    *,
    download_bytes: int = 10_000_000,
    upload_bytes: int = 5_000_000,
    ping_samples: int = 3,
    timeout: float = 20.0,
) -> tuple[float, float, float, str, str]:
    """Pure-Python speed test against Cloudflare's public speed test endpoints."""
    server_name = "Cloudflare Edge"

    # 1. Measure latency (median of small RTT probes)
    rtts_ms: list[float] = []
    for _ in range(max(1, ping_samples)):
        req = urllib.request.Request(
            f"{_CF_BASE}/__down?bytes=0",
            headers={"User-Agent": _USER_AGENT, "Cache-Control": "no-cache"},
        )
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read()
            t1 = time.perf_counter()
            if server_name == "Cloudflare Edge":
                server_name = _extract_cloudflare_server_name(resp.headers)
        rtts_ms.append((t1 - t0) * 1000.0)
    ping_ms = statistics.median(rtts_ms)

    # 2. Measure download throughput
    dl_req = urllib.request.Request(
        f"{_CF_BASE}/__down?bytes={download_bytes}",
        headers={"User-Agent": _USER_AGENT, "Cache-Control": "no-cache"},
    )
    t_dl_start = time.perf_counter()
    total_dl = 0
    with urllib.request.urlopen(dl_req, timeout=timeout) as resp:
        if server_name == "Cloudflare Edge":
            server_name = _extract_cloudflare_server_name(resp.headers)
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total_dl += len(chunk)
    dl_elapsed = max(time.perf_counter() - t_dl_start, 1e-6)
    download_mbps = (total_dl * 8.0) / (dl_elapsed * 1_000_000.0)

    # 3. Measure upload throughput
    payload = b"0" * upload_bytes
    ul_req = urllib.request.Request(
        f"{_CF_BASE}/__up",
        data=payload,
        method="POST",
        headers={
            "User-Agent": _USER_AGENT,
            "Content-Type": "application/octet-stream",
            "Cache-Control": "no-cache",
        },
    )
    t_ul_start = time.perf_counter()
    with urllib.request.urlopen(ul_req, timeout=timeout) as resp:
        resp.read()
    ul_elapsed = max(time.perf_counter() - t_ul_start, 1e-6)
    upload_mbps = (len(payload) * 8.0) / (ul_elapsed * 1_000_000.0)

    return (
        round(download_mbps, 2),
        round(upload_mbps, 2),
        round(ping_ms, 2),
        server_name,
        "cloudflare",
    )


def run_speedtest(
    config: Config | None = None,
    check_busy: bool = True,
    preferred_engine: str = "auto",
) -> SpeedTestResult:
    """Run an internet speed test with optional busy-network skip check.

    Args:
        config: Optional user configuration (supplies ``busy_threshold_mbps``).
        check_busy: When True, checks local background traffic first and skips
            the test if background traffic meets/exceeds the threshold.
        preferred_engine: ``"auto"`` (try ``speedtest`` module then fallback to
            pure-Python Cloudflare), ``"cloudflare"``, or ``"speedtest"``.
    """
    connection_type = detect_connection_type()
    busy_mbps = 0.0

    if check_busy:
        threshold = config.busy_threshold_mbps if config is not None else 5.0
        busy, measured = is_network_busy(threshold_mbps=threshold)
        busy_mbps = measured
        if busy:
            return SpeedTestResult(
                timestamp=_utc_now_iso(),
                download_mbps=0.0,
                upload_mbps=0.0,
                ping_ms=0.0,
                server_name="",
                connection_type=connection_type,
                skipped=True,
                skip_reason="network_busy",
                busy_mbps=measured,
                engine="skipped",
            )

    engine_choice = (preferred_engine or "auto").strip().lower()
    if engine_choice == "cloudflare":
        dl, ul, ping, server, engine = _run_cloudflare_speedtest()
    elif engine_choice in {"speedtest", "speedtest-cli"}:
        dl, ul, ping, server, engine = _run_speedtest_lib()
    else:
        try:
            dl, ul, ping, server, engine = _run_speedtest_lib()
        except Exception:
            dl, ul, ping, server, engine = _run_cloudflare_speedtest()

    return SpeedTestResult(
        timestamp=_utc_now_iso(),
        download_mbps=dl,
        upload_mbps=ul,
        ping_ms=ping,
        server_name=server,
        connection_type=connection_type,
        skipped=False,
        skip_reason="",
        busy_mbps=busy_mbps,
        engine=engine,
    )

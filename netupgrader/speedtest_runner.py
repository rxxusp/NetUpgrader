"""Speed test execution with busy-network guard and pure-Python Cloudflare fallback."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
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
    jitter_ms: float = 0.0
    error: str = ""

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
            "jitter_ms": round(float(self.jitter_ms), 2),
            "error": str(self.error),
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
            jitter_ms=_parse_float(d.get("jitter_ms"), 0.0),
            error=str(d.get("error", "") or ""),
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


def _cloudflare_download_chunk(download_bytes: int, timeout: float) -> tuple[int, Any]:
    dl_req = urllib.request.Request(
        f"{_CF_BASE}/__down?bytes={download_bytes}",
        headers={"User-Agent": _USER_AGENT, "Cache-Control": "no-cache"},
    )
    total_dl = 0
    headers: Any = None
    with urllib.request.urlopen(dl_req, timeout=timeout) as resp:
        headers = resp.headers
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total_dl += len(chunk)
    return total_dl, headers


def _cloudflare_upload_chunk(payload: bytes, timeout: float) -> int:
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
    with urllib.request.urlopen(ul_req, timeout=timeout) as resp:
        resp.read()
    return len(payload)


def _run_cloudflare_speedtest(
    *,
    download_bytes: int = 10_000_000,
    upload_bytes: int = 5_000_000,
    ping_samples: int = 3,
    timeout: float = 20.0,
    adaptive: bool = True,
) -> tuple[float, float, float, float, str, str]:
    """Pure-Python speed test against Cloudflare's public speed test endpoints."""
    server_name = "Cloudflare Edge"

    # 1. Measure latency & jitter (median of RTT probes, mean consecutive delta)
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
    jitter_ms = (
        statistics.mean(abs(rtts_ms[i] - rtts_ms[i - 1]) for i in range(1, len(rtts_ms)))
        if len(rtts_ms) > 1
        else 0.0
    )

    # 2. Measure download throughput (with adaptive multi-stream burst for fast lines)
    t_dl_start = time.perf_counter()
    total_dl, dl_headers = _cloudflare_download_chunk(download_bytes, timeout)
    dl_elapsed = max(time.perf_counter() - t_dl_start, 1e-6)
    if server_name == "Cloudflare Edge":
        server_name = _extract_cloudflare_server_name(dl_headers)
    download_mbps = (total_dl * 8.0) / (dl_elapsed * 1_000_000.0)

    if adaptive and total_dl >= download_bytes and dl_elapsed < 0.75:
        try:
            burst_start = time.perf_counter()
            with ThreadPoolExecutor(max_workers=3) as pool:
                futures = [pool.submit(_cloudflare_download_chunk, 15_000_000, timeout) for _ in range(3)]
                burst_bytes = sum(f.result()[0] for f in futures)
            burst_elapsed = max(time.perf_counter() - burst_start, 1e-6)
            burst_dl_mbps = (burst_bytes * 8.0) / (burst_elapsed * 1_000_000.0)
            download_mbps = max(download_mbps, burst_dl_mbps)
        except Exception:
            pass

    # 3. Measure upload throughput (with adaptive multi-stream burst for fast lines)
    payload = b"0" * upload_bytes
    t_ul_start = time.perf_counter()
    _cloudflare_upload_chunk(payload, timeout)
    ul_elapsed = max(time.perf_counter() - t_ul_start, 1e-6)
    upload_mbps = (len(payload) * 8.0) / (ul_elapsed * 1_000_000.0)

    if adaptive and ul_elapsed < 0.35:
        try:
            burst_payload = b"0" * 8_000_000
            burst_start = time.perf_counter()
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(_cloudflare_upload_chunk, burst_payload, timeout) for _ in range(2)]
                burst_ul_bytes = sum(f.result() for f in futures)
            burst_elapsed = max(time.perf_counter() - burst_start, 1e-6)
            burst_ul_mbps = (burst_ul_bytes * 8.0) / (burst_elapsed * 1_000_000.0)
            upload_mbps = max(upload_mbps, burst_ul_mbps)
        except Exception:
            pass

    return (
        round(download_mbps, 2),
        round(upload_mbps, 2),
        round(ping_ms, 2),
        round(jitter_ms, 2),
        server_name,
        "cloudflare",
    )


def _unpack_engine_result(res: tuple[Any, ...]) -> tuple[float, float, float, float, str, str]:
    """Normalize 5-tuple (dl, ul, ping, server, engine) or 6-tuple with jitter."""
    if len(res) == 6:
        dl, ul, ping, jitter, server, engine = res
        return float(dl), float(ul), float(ping), float(jitter), str(server), str(engine)
    dl, ul, ping, server, engine = res
    return float(dl), float(ul), float(ping), 0.0, str(server), str(engine)


def run_speedtest(
    config: Config | None = None,
    check_busy: bool = True,
    preferred_engine: str = "auto",
) -> SpeedTestResult:
    """Run an internet speed test with optional VPN/busy-network skip checks.

    Args:
        config: Optional user configuration (supplies ``busy_threshold_mbps``,
            ``skip_on_vpn``, and ``preferred_engine``).
        check_busy: When True, skips the test if VPN is active (when ``skip_on_vpn``
            is enabled) or if local background traffic meets/exceeds the threshold.
        preferred_engine: ``"auto"`` (try ``speedtest`` module then fallback to
            pure-Python Cloudflare), ``"cloudflare"``, or ``"speedtest"``.
    """
    connection_type = detect_connection_type()
    busy_mbps = 0.0

    if check_busy:
        skip_on_vpn = config.skip_on_vpn if config is not None else True
        if skip_on_vpn and connection_type == "vpn":
            return SpeedTestResult(
                timestamp=_utc_now_iso(),
                download_mbps=0.0,
                upload_mbps=0.0,
                ping_ms=0.0,
                server_name="",
                connection_type="vpn",
                skipped=True,
                skip_reason="vpn_active",
                busy_mbps=0.0,
                engine="skipped",
                jitter_ms=0.0,
            )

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
                jitter_ms=0.0,
            )

    raw_engine = preferred_engine
    if (not raw_engine or raw_engine.strip().lower() == "auto") and config is not None:
        raw_engine = config.preferred_engine or "auto"
    engine_choice = (raw_engine or "auto").strip().lower()

    if engine_choice == "cloudflare":
        dl, ul, ping, jitter, server, engine = _unpack_engine_result(_run_cloudflare_speedtest())
    elif engine_choice in {"speedtest", "speedtest-cli"}:
        dl, ul, ping, jitter, server, engine = _unpack_engine_result(_run_speedtest_lib())
    else:
        try:
            dl, ul, ping, jitter, server, engine = _unpack_engine_result(_run_speedtest_lib())
        except Exception:
            dl, ul, ping, jitter, server, engine = _unpack_engine_result(_run_cloudflare_speedtest())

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
        jitter_ms=jitter,
    )

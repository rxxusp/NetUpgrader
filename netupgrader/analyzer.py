"""Speed test analysis and ISP complaint fairness evaluation."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from statistics import mean, median

from netupgrader.config import Config
from netupgrader.speedtest_runner import SpeedTestResult


@dataclass
class HourlyBucket:
    """Aggregated speed metrics for a single hour of the day (UTC)."""

    hour: int
    label: str
    avg_download_mbps: float
    avg_upload_mbps: float
    count: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AnalysisSummary:
    """Statistical summary and fairness evaluation over an analysis window."""

    window_days: int
    actual_span_days: float
    total_tests: int
    skipped_tests: int
    plan_download_mbps: float
    plan_upload_mbps: float
    avg_download_mbps: float
    avg_upload_mbps: float
    median_download_mbps: float
    worst_download_mbps: float
    best_download_mbps: float
    worst_upload_mbps: float
    avg_ping_ms: float
    download_pct_of_plan: float
    upload_pct_of_plan: float
    wired_count: int
    wifi_count: int
    unknown_conn_count: int
    wired_avg_download_mbps: float | None
    wifi_avg_download_mbps: float | None
    slowest_hours: list[HourlyBucket]
    hourly_breakdown: list[HourlyBucket]
    first_test_at: str | None
    last_test_at: str | None
    should_complain: bool
    reasons: list[str]
    wifi_warning: bool

    def to_dict(self) -> dict:
        return asdict(self)


def _parse_timestamp(value: str) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a UTC-aware datetime."""
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_hour_12h(hour: int) -> str:
    """Format an integer hour (0-23) as e.g. '7:00 PM'."""
    hour = hour % 24
    period = "AM" if hour < 12 else "PM"
    display = hour % 12
    if display == 0:
        display = 12
    return f"{display}:00 {period}"


def _format_hour_label(hour: int) -> str:
    """Format a 1-hour bucket label such as '7:00 PM - 8:00 PM'."""
    start = _format_hour_12h(hour)
    end = _format_hour_12h((hour + 1) % 24)
    return f"{start} - {end}"


def _normalize_connection_type(conn_type: str) -> str:
    """Normalize connection type labels into 'wired', 'wifi', or 'unknown'."""
    cleaned = (conn_type or "").strip().lower()
    if cleaned in {"wired", "ethernet", "lan"}:
        return "wired"
    if cleaned in {"wifi", "wi-fi", "wireless", "wlan"}:
        return "wifi"
    return "unknown"


def analyze_results(
    results: list[SpeedTestResult],
    config: Config,
    window_days: int | None = None,
) -> AnalysisSummary:
    """Analyze speed test results over the configured window and evaluate complaint readiness.

    The evaluation window is anchored to the latest timestamp present in ``results`` so both
    live histories and pre-sliced historical windows (such as a previous-week comparison)
    behave deterministically.
    """
    effective_window = (
        int(window_days)
        if window_days is not None
        else int(config.evaluation_days or 14)
    )
    if effective_window < 1:
        effective_window = 1

    parsed_pairs: list[tuple[SpeedTestResult, datetime | None]] = [
        (res, _parse_timestamp(res.timestamp)) for res in results
    ]

    valid_dts = [dt for _, dt in parsed_pairs if dt is not None]
    if valid_dts:
        anchor = max(valid_dts)
        cutoff = anchor - timedelta(days=effective_window)
        windowed_pairs = [
            (res, dt) for res, dt in parsed_pairs if dt is None or dt >= cutoff
        ]
    else:
        windowed_pairs = parsed_pairs

    skipped_pairs = [(res, dt) for res, dt in windowed_pairs if res.skipped]
    completed_pairs = [(res, dt) for res, dt in windowed_pairs if not res.skipped]

    total_tests = len(completed_pairs)
    skipped_tests = len(skipped_pairs)

    plan_download = float(config.plan_download_mbps or 0.0)
    plan_upload = float(config.plan_upload_mbps or 0.0)

    if completed_pairs:
        downloads = [float(res.download_mbps) for res, _ in completed_pairs]
        uploads = [float(res.upload_mbps) for res, _ in completed_pairs]
        pings = [float(res.ping_ms) for res, _ in completed_pairs]

        avg_download = round(mean(downloads), 2)
        avg_upload = round(mean(uploads), 2)
        median_download = round(median(downloads), 2)
        worst_download = round(min(downloads), 2)
        best_download = round(max(downloads), 2)
        worst_upload = round(min(uploads), 2)
        avg_ping = round(mean(pings), 2)
    else:
        avg_download = 0.0
        avg_upload = 0.0
        median_download = 0.0
        worst_download = 0.0
        best_download = 0.0
        worst_upload = 0.0
        avg_ping = 0.0

    download_pct = (
        round((avg_download / plan_download) * 100.0, 1)
        if plan_download > 0 and total_tests > 0
        else 0.0
    )
    upload_pct = (
        round((avg_upload / plan_upload) * 100.0, 1)
        if plan_upload > 0 and total_tests > 0
        else 0.0
    )

    dated_completed = [(res, dt) for res, dt in completed_pairs if dt is not None]
    if dated_completed:
        dated_completed.sort(key=lambda item: item[1])
        first_res, first_dt = dated_completed[0]
        last_res, last_dt = dated_completed[-1]
        first_test_at: str | None = first_res.timestamp
        last_test_at: str | None = last_res.timestamp
        actual_span_days = round((last_dt - first_dt).total_seconds() / 86400.0, 2)
    else:
        first_test_at = None
        last_test_at = None
        actual_span_days = 0.0

    wired_downloads: list[float] = []
    wifi_downloads: list[float] = []
    unknown_conn_count = 0

    hourly_data: dict[int, list[tuple[float, float]]] = defaultdict(list)

    for res, dt in completed_pairs:
        conn = _normalize_connection_type(res.connection_type)
        if conn == "wired":
            wired_downloads.append(float(res.download_mbps))
        elif conn == "wifi":
            wifi_downloads.append(float(res.download_mbps))
        else:
            unknown_conn_count += 1

        if dt is not None:
            hour = dt.astimezone(timezone.utc).hour
            hourly_data[hour].append((float(res.download_mbps), float(res.upload_mbps)))

    wired_count = len(wired_downloads)
    wifi_count = len(wifi_downloads)
    wired_avg_download = round(mean(wired_downloads), 2) if wired_downloads else None
    wifi_avg_download = round(mean(wifi_downloads), 2) if wifi_downloads else None

    wifi_warning = bool(total_tests > 0 and (wifi_count / total_tests) > 0.5)

    hourly_breakdown: list[HourlyBucket] = []
    for hour in sorted(hourly_data.keys()):
        samples = hourly_data[hour]
        hourly_breakdown.append(
            HourlyBucket(
                hour=hour,
                label=_format_hour_label(hour),
                avg_download_mbps=round(mean(dl for dl, _ in samples), 2),
                avg_upload_mbps=round(mean(ul for _, ul in samples), 2),
                count=len(samples),
            )
        )

    slowest_hours = sorted(
        hourly_breakdown,
        key=lambda bucket: (bucket.avg_download_mbps, -bucket.count, bucket.hour),
    )[:3]

    min_tests = int(config.min_tests)
    threshold_pct = float(config.threshold_percent)
    threshold_mbps = plan_download * (threshold_pct / 100.0)

    has_plan = plan_download > 0
    has_enough_tests = total_tests >= min_tests
    below_threshold = has_plan and total_tests > 0 and avg_download < threshold_mbps

    should_complain = bool(has_plan and has_enough_tests and below_threshold)

    reasons: list[str] = []
    if not has_plan:
        reasons.append(
            "Plan download speed is not configured (set plan_download_mbps > 0 to evaluate performance)."
        )
    else:
        if has_enough_tests:
            reasons.append(
                f"{total_tests}/{min_tests} completed tests collected over {actual_span_days:.1f} days "
                f"({skipped_tests} busy-network tests excluded)."
            )
        else:
            remaining = max(0, min_tests - total_tests)
            reasons.append(
                f"{total_tests}/{min_tests} completed tests collected "
                f"({remaining} more needed before a complaint is recommended)."
            )

        if total_tests == 0:
            reasons.append("No completed speed tests recorded in this evaluation window yet.")
        elif below_threshold:
            reasons.append(
                f"Average download {avg_download:.1f} Mbps is {download_pct:.1f}% of your "
                f"{plan_download:g} Mbps plan (below {threshold_pct:g}% threshold of {threshold_mbps:.1f} Mbps)."
            )
        else:
            reasons.append(
                f"Average download {avg_download:.1f} Mbps is {download_pct:.1f}% of your "
                f"{plan_download:g} Mbps plan (at or above {threshold_pct:g}% threshold of {threshold_mbps:.1f} Mbps)."
            )

    if wifi_warning:
        reasons.append(
            f"Wi-Fi note: {wifi_count}/{total_tests} tests were run over Wi-Fi; "
            "wired Ethernet tests strengthen evidence against ISP pushback."
        )

    return AnalysisSummary(
        window_days=effective_window,
        actual_span_days=actual_span_days,
        total_tests=total_tests,
        skipped_tests=skipped_tests,
        plan_download_mbps=plan_download,
        plan_upload_mbps=plan_upload,
        avg_download_mbps=avg_download,
        avg_upload_mbps=avg_upload,
        median_download_mbps=median_download,
        worst_download_mbps=worst_download,
        best_download_mbps=best_download,
        worst_upload_mbps=worst_upload,
        avg_ping_ms=avg_ping,
        download_pct_of_plan=download_pct,
        upload_pct_of_plan=upload_pct,
        wired_count=wired_count,
        wifi_count=wifi_count,
        unknown_conn_count=unknown_conn_count,
        wired_avg_download_mbps=wired_avg_download,
        wifi_avg_download_mbps=wifi_avg_download,
        slowest_hours=slowest_hours,
        hourly_breakdown=hourly_breakdown,
        first_test_at=first_test_at,
        last_test_at=last_test_at,
        should_complain=should_complain,
        reasons=reasons,
        wifi_warning=wifi_warning,
    )

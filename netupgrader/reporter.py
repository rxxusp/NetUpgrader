"""Human-friendly reports, polite ISP complaint drafting, and next-step guidance."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import html
from pathlib import Path

from netupgrader.analyzer import AnalysisSummary
from netupgrader.config import Config, find_isp_entry


@dataclass
class ComplaintDraft:
    """Prepared complaint email awaiting user review and explicit confirmation."""

    subject: str
    body: str
    to_email: str
    attachment_path: str
    created_at: str
    summary: dict

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> ComplaintDraft:
        return cls(
            subject=str(d.get("subject", "")),
            body=str(d.get("body", "")),
            to_email=str(d.get("to_email", "")),
            attachment_path=str(d.get("attachment_path", "")),
            created_at=str(d.get("created_at", "")),
            summary=dict(d.get("summary") or {}),
        )


def get_next_steps(country: str = "US", provider_name: str = "") -> list[str]:
    """Return practical, human-executed next steps for resolving slow internet speeds.

    NetUpgrader never escalates or contacts regulators automatically; every item below
    is an optional action the user can take themselves.
    """
    isp_entry = find_isp_entry(provider_name) if provider_name else None
    effective_country = (country or (isp_entry or {}).get("country") or "US").strip().upper()
    provider_label = provider_name.strip() or (isp_entry or {}).get("name") or "your ISP"

    steps = [
        (
            f"Contact {provider_label} technical support or customer retention with your "
            "attached CSV speed log and ask for a line-signal check, modem reprovisioning, "
            "or a service credit for sustained underperformance."
        ),
        (
            "Run a few tests directly over wired Ethernet (connected to your modem or primary "
            "router) if most measurements were on Wi-Fi, so support cannot dismiss the data as "
            "local wireless interference."
        ),
    ]

    if isp_entry and isp_entry.get("escalation_url"):
        label = isp_entry.get("escalation_label") or "Telecom Regulator"
        url = isp_entry["escalation_url"]
        steps.append(
            f"If {provider_label} does not resolve the issue, you can manually file a consumer "
            f"complaint with {label} at {url} (NetUpgrader never escalates automatically)."
        )
    elif effective_country in {"US", "USA", "UNITED STATES"}:
        steps.append(
            "If the issue persists after contacting your ISP, you can manually file an informal "
            "consumer complaint with the FCC at https://consumercomplaints.fcc.gov "
            "(NetUpgrader never escalates automatically)."
        )
    elif effective_country in {"CA", "CAN", "CANADA"}:
        steps.append(
            "If the issue persists after contacting your ISP, you can manually submit a complaint "
            "to the CCTS at https://www.ccts-cprst.ca or review CRTC guidance at https://crtc.gc.ca "
            "(NetUpgrader never escalates automatically)."
        )
    elif effective_country in {"UK", "GB", "GBR", "UNITED KINGDOM"}:
        steps.append(
            "If the issue persists after contacting your ISP, you can check Ofcom's broadband "
            "speed complaint guidance at https://www.ofcom.org.uk/complaints and use your provider's "
            "approved Alternative Dispute Resolution (ADR) scheme "
            "(NetUpgrader never escalates automatically)."
        )
    elif effective_country in {"AU", "AUS", "AUSTRALIA"}:
        steps.append(
            "If the issue persists after contacting your ISP, you can manually lodge a complaint "
            "with the Telecommunications Industry Ombudsman (TIO) at https://www.tio.com.au "
            "(NetUpgrader never escalates automatically)."
        )
    elif effective_country in {"DE", "DEU", "GERMANY"}:
        steps.append(
            "If the issue persists after contacting your ISP, you can manually submit a complaint "
            "to the Bundesnetzagentur at https://www.bundesnetzagentur.de "
            "(NetUpgrader never escalates automatically)."
        )
    elif effective_country in {"FR", "FRA", "FRANCE"}:
        steps.append(
            "If the issue persists after contacting your ISP, you can manually report the issue "
            "via Arcep's consumer portal at https://jalerte.arcep.fr/ "
            "(NetUpgrader never escalates automatically)."
        )
    elif effective_country in {"NL", "NLD", "NETHERLANDS"}:
        steps.append(
            "If the issue persists after contacting your ISP, you can review consumer guidance "
            "at ACM ConsuWijzer (https://www.consuwijzer.nl/) "
            "(NetUpgrader never escalates automatically)."
        )
    elif effective_country in {"EU", "EEA"}:
        steps.append(
            "If the issue persists after contacting your ISP, you can manually share your CSV "
            "speed log with your national EU telecommunications regulator (NRAs coordinated by BEREC "
            "at https://www.berec.europa.eu) (NetUpgrader never escalates automatically)."
        )
    else:
        steps.append(
            "If the issue persists after contacting your ISP, you can manually share your CSV "
            "speed log with your local national telecommunications regulator or consumer protection "
            "agency (NetUpgrader never escalates automatically)."
        )

    steps.append(
        "Keep automated hourly checks running after any technician visit or plan adjustment "
        "to verify whether speeds actually return to your advertised tier."
    )
    return steps


def _format_connection_summary_line(summary: AnalysisSummary) -> str:
    """Create a concise wired vs Wi-Fi summary sentence for complaint emails."""
    parts: list[str] = []
    if summary.wired_count > 0 and summary.wired_avg_download_mbps is not None:
        parts.append(
            f"Wired Ethernet: {summary.wired_count} tests "
            f"(avg {summary.wired_avg_download_mbps:.1f} Mbps download)"
        )
    if summary.wifi_count > 0 and summary.wifi_avg_download_mbps is not None:
        parts.append(
            f"Wi-Fi: {summary.wifi_count} tests "
            f"(avg {summary.wifi_avg_download_mbps:.1f} Mbps download)"
        )
    if summary.vpn_count > 0:
        parts.append(f"VPN (--force): {summary.vpn_count} tests")
    if summary.unknown_conn_count > 0:
        parts.append(f"Other/Unknown: {summary.unknown_conn_count} tests")

    if not parts:
        return "No connection type data recorded."
    return "; ".join(parts)


def build_complaint_draft(
    summary: AnalysisSummary,
    config: Config,
    attachment_path: Path,
) -> ComplaintDraft:
    """Draft a polite, factual, evidence-backed ISP complaint email."""
    provider = config.provider_name.strip() or "Internet Service Provider"
    isp_entry = find_isp_entry(provider) if config.provider_name else None
    to_email = (config.provider_email or "").strip() or (
        (isp_entry or {}).get("support_email", "")
    )

    plan_dl_str = f"{summary.plan_download_mbps:g} Mbps" if summary.plan_download_mbps > 0 else "N/A"
    plan_ul_str = f"{summary.plan_upload_mbps:g} Mbps" if summary.plan_upload_mbps > 0 else "N/A"

    subject = (
        f"Internet Speed Performance Inquiry - {provider} "
        f"({summary.avg_download_mbps:.1f} Mbps avg vs {plan_dl_str} plan)"
    )

    period_range = (
        f"{summary.first_test_at} to {summary.last_test_at}"
        if summary.first_test_at and summary.last_test_at
        else f"the past {summary.window_days} days"
    )

    lines: list[str] = [
        f"Hello {provider} Customer Support Team,",
        "",
        (
            "I am writing to share automated speed measurements for my internet service, "
            "which has consistently measured well below my subscribed plan speed."
        ),
        "",
    ]

    account_lines: list[str] = []
    if config.customer_name.strip():
        account_lines.append(f"- Subscriber Name: {config.customer_name.strip()}")
    if config.account_number.strip():
        account_lines.append(f"- Account Number: {config.account_number.strip()}")
    account_lines.append(f"- Subscribed Plan: {plan_dl_str} download / {plan_ul_str} upload")
    lines.extend(["Account & Plan Details:", *account_lines, ""])

    lines.extend(
        [
            "Measurement Summary:",
            f"- Evaluation Period: {period_range} ({summary.actual_span_days:.1f} days within {summary.window_days}-day window)",
            (
                f"- Completed Speed Tests: {summary.total_tests} "
                f"({summary.skipped_tests} tests were automatically skipped and excluded whenever "
                "local home network traffic was busy, ensuring idle-line measurements)"
            ),
            (
                f"- Average Download Speed: {summary.avg_download_mbps:.1f} Mbps "
                f"({summary.download_pct_of_plan:.1f}% of advertised {plan_dl_str})"
            ),
            f"- Median Download Speed: {summary.median_download_mbps:.1f} Mbps",
            f"- 10th-Percentile (Slow-Hour) Download Speed: {summary.p10_download_mbps:.1f} Mbps",
            (
                f"- Worst / Best Download Speed: {summary.worst_download_mbps:.1f} Mbps / "
                f"{summary.best_download_mbps:.1f} Mbps"
            ),
            (
                f"- Average / Worst Upload Speed: {summary.avg_upload_mbps:.1f} Mbps / "
                f"{summary.worst_upload_mbps:.1f} Mbps"
                + (
                    f" ({summary.upload_pct_of_plan:.1f}% of advertised {plan_ul_str})"
                    if summary.plan_upload_mbps > 0
                    else ""
                )
            ),
            (
                f"- Average Ping Latency: {summary.avg_ping_ms:.1f} ms"
                + (f" (jitter {summary.avg_jitter_ms:.1f} ms)" if summary.avg_jitter_ms > 0 else "")
            ),
            f"- Connection Breakdown: {_format_connection_summary_line(summary)}",
        ]
    )

    if summary.plan_download_mbps > 0 and summary.total_tests > 0:
        lines.append(
            f"- Plan Consistency: {summary.consistency_pct:.1f}% of completed tests met at least "
            f"{config.threshold_percent:g}% of the subscribed plan"
        )
    if summary.failed_tests > 0:
        lines.append(
            f"- Connection Errors/Outages: {summary.failed_tests} scheduled test(s) could not complete"
        )
    if summary.peak_congestion_warning and summary.slowest_hours:
        lines.append(
            f"- Peak-Hour Congestion Pattern: {summary.slowest_hours[0].label} (UTC) averaged only "
            f"{summary.slowest_hours[0].avg_download_mbps:.1f} Mbps"
        )

    if summary.wired_count > 0:
        lines.append(
            "  (Including direct wired Ethernet measurements confirms the slowdown is not "
            "solely caused by local Wi-Fi interference.)"
        )

    if summary.slowest_hours:
        lines.append("")
        lines.append("Slowest Hours Observed (UTC):")
        for bucket in summary.slowest_hours:
            lines.append(
                f"- {bucket.label}: {bucket.avg_download_mbps:.1f} Mbps avg download "
                f"({bucket.count} tests)"
            )

    att_name = Path(attachment_path).name if str(attachment_path) else "speed_log.csv"
    lines.extend(
        [
            "",
            (
                f"The complete timestamped CSV log ({att_name}) is attached for your engineering "
                "and support team's review."
            ),
            "",
            (
                "Could you please check my line signal levels, provisioning, and neighborhood node "
                "capacity to help restore speeds closer to my subscribed plan, or advise on an "
                "appropriate billing credit while this is investigated?"
            ),
            "",
            "Thank you for your time and assistance.",
            "",
            "Sincerely,",
            config.customer_name.strip() or "A Valued Subscriber",
        ]
    )

    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return ComplaintDraft(
        subject=subject,
        body="\n".join(lines),
        to_email=to_email,
        attachment_path=str(attachment_path),
        created_at=created_at,
        summary=summary.to_dict(),
    )


def _render_ascii_gauge(pct: float, width: int = 24) -> str:
    """Render a clean ASCII progress bar for speed percentage of plan."""
    clamped = max(0.0, min(100.0, pct))
    filled = int(round((clamped / 100.0) * width))
    empty = max(0, width - filled)
    return f"[{'#' * filled}{'-' * empty}] {pct:.1f}%"


def _status_label(summary: AnalysisSummary, config: Config) -> str:
    """Return a concise status headline for the report."""
    if summary.total_tests == 0:
        return "NO DATA YET"
    if summary.should_complain:
        return "COMPLAINT READY (Persistently Below Plan)"
    if (
        summary.plan_download_mbps > 0
        and summary.avg_download_mbps
        < summary.plan_download_mbps * (config.threshold_percent / 100.0)
    ):
        return "BELOW TARGET (Gathering More Tests)"
    return "HEALTHY"


def _compute_trend_line(
    summary: AnalysisSummary,
    previous_summary: AnalysisSummary | None,
) -> str | None:
    """Format a comparison line between current and previous periods."""
    if not previous_summary or previous_summary.total_tests == 0 or summary.total_tests == 0:
        return None
    diff = summary.avg_download_mbps - previous_summary.avg_download_mbps
    pct_change = (
        (diff / previous_summary.avg_download_mbps) * 100.0
        if previous_summary.avg_download_mbps > 0
        else 0.0
    )
    direction = "up" if diff > 0.05 else ("down" if diff < -0.05 else "steady")
    sign = "+" if diff >= 0 else ""
    return (
        f"Trend vs previous period: {sign}{diff:.1f} Mbps ({sign}{pct_change:.1f}%, {direction}) "
        f"[was {previous_summary.avg_download_mbps:.1f} Mbps]"
    )


def format_weekly_report_text(
    summary: AnalysisSummary,
    config: Config,
    previous_summary: AnalysisSummary | None = None,
) -> str:
    """Format a clear, readable plain-text report for terminal display or plain-text email."""
    provider = config.provider_name.strip() or "Your ISP"
    status = _status_label(summary, config)
    below_target = (
        summary.total_tests > 0
        and summary.plan_download_mbps > 0
        and summary.avg_download_mbps
        < summary.plan_download_mbps * (config.threshold_percent / 100.0)
    )

    lines: list[str] = [
        "=" * 64,
        f"NetUpgrader Internet Speed Report ({summary.window_days}-Day Summary)",
        "=" * 64,
        f"Provider : {provider}",
        f"Status   : {status}",
        (
            f"Tests    : {summary.total_tests} completed, {summary.skipped_tests} skipped (busy network)"
            f" over {summary.actual_span_days:.1f} days"
        ),
    ]

    if summary.plan_download_mbps > 0:
        lines.append(
            f"Plan     : {summary.plan_download_mbps:g} Mbps down / "
            f"{summary.plan_upload_mbps:g} Mbps up (threshold {config.threshold_percent:g}%)"
        )
    else:
        lines.append("Plan     : Not configured yet")

    lines.append("")

    if summary.total_tests == 0:
        lines.append("No completed speed tests recorded in this window yet.")
        lines.append("Run `netupgrader test` or enable hourly background checks to start logging.")
    else:
        if summary.plan_download_mbps > 0:
            gauge = _render_ascii_gauge(summary.download_pct_of_plan)
            lines.append(
                f"Download vs Plan : {gauge} "
                f"({summary.avg_download_mbps:.1f} / {summary.plan_download_mbps:g} Mbps)"
            )
        else:
            lines.append(f"Average Download : {summary.avg_download_mbps:.1f} Mbps")

        trend = _compute_trend_line(summary, previous_summary)
        if trend:
            lines.append(trend)

        lines.extend(
            [
                "",
                "Speed Details:",
                f"  Download : avg {summary.avg_download_mbps:.1f} | median {summary.median_download_mbps:.1f} | "
                f"p10 {summary.p10_download_mbps:.1f} | worst {summary.worst_download_mbps:.1f} | best {summary.best_download_mbps:.1f} Mbps",
                f"  Upload   : avg {summary.avg_upload_mbps:.1f} | worst {summary.worst_upload_mbps:.1f} Mbps"
                + (
                    f" ({summary.upload_pct_of_plan:.1f}% of plan)"
                    if summary.plan_upload_mbps > 0
                    else ""
                ),
                (
                    f"  Ping     : avg {summary.avg_ping_ms:.1f} ms"
                    + (f" | jitter {summary.avg_jitter_ms:.1f} ms" if summary.avg_jitter_ms > 0 else "")
                ),
                *(
                    [f"  Consistency : {summary.consistency_pct:.1f}% of tests met {config.threshold_percent:g}% target"]
                    if summary.plan_download_mbps > 0
                    else []
                ),
                *(
                    [f"  Failed   : {summary.failed_tests} test(s) failed due to connection errors"]
                    if summary.failed_tests > 0
                    else []
                ),
                "",
                "Connection Type Breakdown:",
                f"  {_format_connection_summary_line(summary)}",
            ]
        )

        if summary.wifi_warning:
            lines.append(
                "  [!] Most tests were recorded over Wi-Fi. Consider running wired Ethernet tests "
                "so results cannot be dismissed as wireless interference."
            )

        if summary.slowest_hours:
            lines.append("")
            lines.append("Slowest Hours (UTC):")
            for bucket in summary.slowest_hours:
                lines.append(
                    f"  - {bucket.label}: {bucket.avg_download_mbps:.1f} Mbps avg ({bucket.count} tests)"
                )

    lines.append("")
    lines.append("Complaint Readiness:")
    for reason in summary.reasons:
        lines.append(f"  * {reason}")

    if summary.should_complain or below_target:
        lines.append("")
        lines.append("Suggested Next Steps (Optional - No Automatic Escalation):")
        for idx, step in enumerate(get_next_steps(config.country, config.provider_name), start=1):
            lines.append(f"  {idx}. {step}")
    elif summary.total_tests > 0:
        lines.append("")
        lines.append(
            "Everything looks healthy right now! NetUpgrader will keep monitoring quietly in the background."
        )

    lines.append("=" * 64)
    return "\n".join(lines)


def format_weekly_report_html(
    summary: AnalysisSummary,
    config: Config,
    previous_summary: AnalysisSummary | None = None,
) -> str:
    """Format a clean, inline-styled HTML email version of the weekly report."""
    provider = html.escape(config.provider_name.strip() or "Your ISP")
    status = _status_label(summary, config)
    below_target = (
        summary.total_tests > 0
        and summary.plan_download_mbps > 0
        and summary.avg_download_mbps
        < summary.plan_download_mbps * (config.threshold_percent / 100.0)
    )

    if summary.should_complain:
        badge_bg, badge_fg = "#fee2e2", "#991b1b"
    elif below_target:
        badge_bg, badge_fg = "#fef3c7", "#92400e"
    elif summary.total_tests == 0:
        badge_bg, badge_fg = "#e2e8f0", "#334155"
    else:
        badge_bg, badge_fg = "#dcfce7", "#166534"

    bar_pct = max(0.0, min(100.0, summary.download_pct_of_plan))
    bar_color = "#dc2626" if below_target else "#16a34a"
    trend = _compute_trend_line(summary, previous_summary)

    slowest_rows = ""
    if summary.slowest_hours:
        rows = []
        for bucket in summary.slowest_hours:
            rows.append(
                "<tr>"
                f"<td style='padding:6px 10px;border-bottom:1px solid #e2e8f0;'>{html.escape(bucket.label)}</td>"
                f"<td style='padding:6px 10px;border-bottom:1px solid #e2e8f0;text-align:right;'>{bucket.avg_download_mbps:.1f} Mbps</td>"
                f"<td style='padding:6px 10px;border-bottom:1px solid #e2e8f0;text-align:right;'>{bucket.count}</td>"
                "</tr>"
            )
        slowest_rows = (
            "<h3 style='margin:20px 0 8px;font-size:15px;color:#0f172a;'>Slowest Hours (UTC)</h3>"
            "<table style='width:100%;border-collapse:collapse;font-size:14px;'>"
            "<thead><tr style='background:#f8fafc;text-align:left;'>"
            "<th style='padding:6px 10px;border-bottom:1px solid #cbd5e1;'>Hour Window</th>"
            "<th style='padding:6px 10px;border-bottom:1px solid #cbd5e1;text-align:right;'>Avg Download</th>"
            "<th style='padding:6px 10px;border-bottom:1px solid #cbd5e1;text-align:right;'>Tests</th>"
            "</tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table>"
        )

    reasons_html = "".join(
        f"<li style='margin-bottom:4px;'>{html.escape(reason)}</li>" for reason in summary.reasons
    )

    wifi_callout = ""
    if summary.wifi_warning:
        wifi_callout = (
            "<div style='margin-top:12px;padding:10px 12px;background:#fffbeb;"
            "border:1px solid #fde68a;border-radius:6px;color:#92400e;font-size:13px;'>"
            "<strong>Wi-Fi Caveat:</strong> Over half of tests were recorded over Wi-Fi. "
            "Running wired Ethernet tests makes ISP complaints much stronger."
            "</div>"
        )

    next_steps_html = ""
    if summary.should_complain or below_target:
        step_items = "".join(
            f"<li style='margin-bottom:6px;'>{html.escape(step)}</li>"
            for step in get_next_steps(config.country, config.provider_name)
        )
        next_steps_html = (
            "<h3 style='margin:20px 0 8px;font-size:15px;color:#0f172a;'>"
            "Suggested Next Steps (Optional &mdash; No Automatic Escalation)</h3>"
            f"<ol style='margin:0;padding-left:20px;font-size:14px;color:#334155;'>{step_items}</ol>"
        )
    elif summary.total_tests > 0:
        next_steps_html = (
            "<p style='margin-top:16px;padding:10px 12px;background:#f0fdf4;border:1px solid #bbf7d0;"
            "border-radius:6px;color:#166534;font-size:14px;'>"
            "Your connection is performing well within expectations. NetUpgrader will continue monitoring quietly."
            "</p>"
        )

    trend_html = (
        f"<p style='margin:8px 0 0;font-size:13px;color:#475569;'>{html.escape(trend)}</p>"
        if trend
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>NetUpgrader Weekly Speed Report</title>
</head>
<body style="margin:0;padding:24px;background:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#1e293b;">
  <div style="max-width:620px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:10px;padding:24px;">
    <div style="display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #e2e8f0;padding-bottom:14px;margin-bottom:18px;">
      <div>
        <h2 style="margin:0;font-size:20px;color:#0f172a;">NetUpgrader Speed Report</h2>
        <div style="font-size:13px;color:#64748b;margin-top:4px;">{provider} &bull; {summary.window_days}-day window</div>
      </div>
      <span style="display:inline-block;padding:4px 10px;border-radius:999px;font-size:12px;font-weight:600;background:{badge_bg};color:{badge_fg};">{html.escape(status)}</span>
    </div>

    <div style="margin-bottom:18px;">
      <div style="font-size:13px;color:#475569;margin-bottom:6px;">
        Average Download vs Plan: <strong>{summary.avg_download_mbps:.1f} Mbps</strong>
        {f"of {summary.plan_download_mbps:g} Mbps ({summary.download_pct_of_plan:.1f}%)" if summary.plan_download_mbps > 0 else "(plan not set)"}
      </div>
      <div style="width:100%;height:12px;background:#e2e8f0;border-radius:999px;overflow:hidden;">
        <div style="width:{bar_pct:.1f}%;height:100%;background:{bar_color};"></div>
      </div>
      {trend_html}
    </div>

    <table style="width:100%;border-collapse:collapse;font-size:14px;margin-bottom:14px;">
      <tr>
        <td style="padding:8px;background:#f8fafc;border:1px solid #e2e8f0;"><strong>Completed Tests</strong><br>{summary.total_tests} ({summary.skipped_tests} skipped{f", {summary.failed_tests} failed" if summary.failed_tests > 0 else ""})</td>
        <td style="padding:8px;background:#f8fafc;border:1px solid #e2e8f0;"><strong>Median / P10 / Worst</strong><br>{summary.median_download_mbps:.1f} / {summary.p10_download_mbps:.1f} / {summary.worst_download_mbps:.1f} Mbps</td>
        <td style="padding:8px;background:#f8fafc;border:1px solid #e2e8f0;"><strong>Avg Upload / Ping</strong><br>{summary.avg_upload_mbps:.1f} Mbps / {summary.avg_ping_ms:.1f} ms{f" (jitter {summary.avg_jitter_ms:.1f} ms)" if summary.avg_jitter_ms > 0 else ""}</td>
      </tr>
    </table>
    {f"<p style='font-size:13px;color:#475569;margin:6px 0;'><strong>Plan Consistency:</strong> {summary.consistency_pct:.1f}% of tests met at least {config.threshold_percent:g}% of plan.</p>" if summary.plan_download_mbps > 0 and summary.total_tests > 0 else ""}

    <p style="font-size:13px;color:#475569;margin:10px 0;">
      <strong>Connection Breakdown:</strong> {html.escape(_format_connection_summary_line(summary))}
    </p>
    {wifi_callout}
    {slowest_rows}

    <h3 style="margin:20px 0 8px;font-size:15px;color:#0f172a;">Complaint Readiness</h3>
    <ul style="margin:0;padding-left:20px;font-size:14px;color:#334155;">{reasons_html}</ul>

    {next_steps_html}

    <p style="margin-top:24px;padding-top:12px;border-top:1px solid #e2e8f0;font-size:12px;color:#94a3b8;">
      Generated locally by NetUpgrader &mdash; your data stays on your machine.
    </p>
  </div>
</body>
</html>
"""

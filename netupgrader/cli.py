"""Friendly command-line interface for NetUpgrader (Internet Speed Watchdog)."""

from __future__ import annotations

import argparse
import getpass
import importlib.util
import json
import os
import platform
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from netupgrader.analyzer import AnalysisSummary, analyze_results
from netupgrader.config import (
    Config,
    EmailConfig,
    config_exists,
    find_isp_entry,
    get_config_path,
    get_data_dir,
    load_config,
    save_config,
)
from netupgrader.isp import detect_isp_safe
from netupgrader.mailer import SMTP_PRESETS, MailerError, send_complaint, send_email
from netupgrader.network import detect_connection_type
from netupgrader.reporter import (
    build_complaint_draft,
    format_weekly_report_html,
    format_weekly_report_text,
    get_next_steps,
)
from netupgrader.scheduler import (
    get_schedule_status,
    install_schedule,
    uninstall_schedule,
)
from netupgrader.speedtest_runner import SpeedTestResult, run_speedtest
from netupgrader.storage import (
    append_result,
    clear_pending_complaint,
    export_spreadsheet,
    load_pending_complaint,
    load_results,
    load_sent_complaints,
    save_pending_complaint,
)
from netupgrader.web_ui import run_ui, sanitize_config_dict


def _get_version() -> str:
    try:
        from netupgrader import __version__

        return str(__version__)
    except Exception:
        return "0.1.0"


def _parse_iso_utc(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _prompt(label: str, default: str = "", input_fn: Callable[[str], str] | None = None) -> str:
    fn = input_fn if input_fn is not None else input
    suffix = f" [{default}]" if default else ""
    raw = fn(f"{label}{suffix}: ").strip()
    return raw if raw else default


def _prompt_float(
    label: str,
    default: float = 0.0,
    input_fn: Callable[[str], str] | None = None,
) -> float:
    default_str = f"{default:g}" if default > 0 else ""
    while True:
        raw = _prompt(label, default=default_str, input_fn=input_fn)
        if not raw:
            return default
        try:
            val = float(raw)
            if val < 0:
                print("Please enter a non-negative number.")
                continue
            return val
        except ValueError:
            print("Please enter a valid number (e.g. 300).")


def _prompt_yes_no(
    label: str,
    default: bool = True,
    input_fn: Callable[[str], str] | None = None,
) -> bool:
    fn = input_fn if input_fn is not None else input
    hint = "Y/n" if default else "y/N"
    raw = fn(f"{label} [{hint}]: ").strip().lower()
    if not raw:
        return default
    return raw in ("y", "yes", "1", "true")


def _prompt_secret(label: str, has_existing: bool = False) -> str:
    hint = " [leave blank to keep saved]" if has_existing else ""
    if sys.stdin.isatty():
        return getpass.getpass(f"{label}{hint}: ")
    return input(f"{label}{hint}: ")


def _cmd_setup(args: argparse.Namespace, data_dir: Path | None) -> int:
    print("Welcome to NetUpgrader — Internet Speed Watchdog Setup")
    print("-" * 54)

    cfg = load_config(data_dir=data_dir)

    print("Detecting your Internet Service Provider...")
    detected = detect_isp_safe()
    if detected is not None:
        location = ", ".join(p for p in (detected.city, detected.region, detected.country) if p)
        loc_text = f" ({location})" if location else ""
        print(f"  Detected ISP: {detected.provider_name} | IP: {detected.ip}{loc_text}")
        if detected.suggested_email:
            print(f"  Suggested support email: {detected.suggested_email}")
        default_provider = detected.provider_name or cfg.provider_name
        default_email = detected.suggested_email or cfg.provider_email
        default_country = detected.country or cfg.country or "US"
        cfg.detected_ip = detected.ip
    else:
        print("  Could not auto-detect ISP right now (offline or lookup blocked). You can enter it manually.")
        default_provider = cfg.provider_name
        default_email = cfg.provider_email
        default_country = cfg.country or "US"

    provider_name = _prompt("Internet provider name", default=default_provider)
    isp_entry = find_isp_entry(provider_name) if provider_name else None
    if isp_entry:
        if provider_name.strip().lower() != default_provider.strip().lower() or not default_email:
            default_email = isp_entry.get("support_email", "") or default_email
        if isp_entry.get("country"):
            default_country = isp_entry["country"]

    provider_email = _prompt("Provider support email (for complaints)", default=default_email)
    plan_download = _prompt_float("Advertised plan download speed (Mbps)", default=cfg.plan_download_mbps)
    plan_upload = _prompt_float("Advertised plan upload speed (Mbps)", default=cfg.plan_upload_mbps)

    customer_name = _prompt("Your name (optional, for email sign-off)", default=cfg.customer_name)
    account_number = _prompt("ISP account number (optional)", default=cfg.account_number)

    confirm_before_send = _prompt_yes_no(
        "Always ask for your confirmation before sending any ISP complaint?",
        default=cfg.confirm_before_send,
    )

    email_cfg = EmailConfig(
        enabled=cfg.email.enabled,
        smtp_host=cfg.email.smtp_host,
        smtp_port=cfg.email.smtp_port,
        use_tls=cfg.email.use_tls,
        use_ssl=cfg.email.use_ssl,
        username=cfg.email.username,
        password=cfg.email.password,
        from_address=cfg.email.from_address,
    )
    weekly_report_email = cfg.weekly_report_email

    if _prompt_yes_no(
        "Configure outgoing SMTP email (for weekly reports and ISP complaints)?",
        default=cfg.email.enabled,
    ):
        preset_names = list(SMTP_PRESETS.keys()) + ["custom"]
        print(f"  Available presets: {', '.join(preset_names)}")
        chosen = _prompt("Email preset", default="gmail").lower()
        if chosen in SMTP_PRESETS:
            preset = SMTP_PRESETS[chosen]
            email_cfg.smtp_host = preset["smtp_host"]
            email_cfg.smtp_port = int(preset["smtp_port"])
            email_cfg.use_tls = bool(preset.get("use_tls", True))
            email_cfg.use_ssl = bool(preset.get("use_ssl", False))
            if preset.get("help_note"):
                print(f"  Tip: {preset['help_note']}")
        else:
            email_cfg.smtp_host = _prompt("SMTP host", default=email_cfg.smtp_host)
            port_str = _prompt("SMTP port", default=str(email_cfg.smtp_port or 587))
            try:
                email_cfg.smtp_port = int(port_str)
            except ValueError:
                email_cfg.smtp_port = 587
            email_cfg.use_tls = _prompt_yes_no("Use STARTTLS?", default=email_cfg.use_tls)
            email_cfg.use_ssl = not email_cfg.use_tls and _prompt_yes_no(
                "Use SSL?", default=email_cfg.use_ssl
            )

        email_cfg.username = _prompt("SMTP username / email", default=email_cfg.username)
        new_pw = _prompt_secret("SMTP password / app password", has_existing=bool(email_cfg.password))
        if new_pw:
            email_cfg.password = new_pw
        email_cfg.from_address = _prompt(
            "From address",
            default=email_cfg.from_address or email_cfg.username,
        )
        email_cfg.enabled = True
        weekly_report_email = _prompt_yes_no(
            "Email yourself a weekly speed summary?",
            default=True,
        )
    else:
        email_cfg.enabled = False

    cfg.provider_name = provider_name
    cfg.provider_email = provider_email
    cfg.country = default_country
    cfg.plan_download_mbps = plan_download
    cfg.plan_upload_mbps = plan_upload
    cfg.customer_name = customer_name
    cfg.account_number = account_number
    cfg.confirm_before_send = confirm_before_send
    cfg.weekly_report_email = weekly_report_email
    cfg.email = email_cfg
    cfg.setup_complete = True

    saved_path = save_config(cfg, data_dir=data_dir)
    print(f"\nConfiguration saved to {saved_path}")

    if _prompt_yes_no(
        "Enable hourly background speed checks & weekly reports now?",
        default=False,
    ):
        sched_result = install_schedule()
        print(f"  Scheduler ({sched_result.get('platform', 'os')}): {sched_result.get('details', 'updated')}")

    print("\nAll set! Helpful next commands:")
    print("  netupgrader          Open the simple Web UI")
    print("  netupgrader test     Run a speed test now")
    print("  netupgrader status   Check your speed summary & complaint readiness")
    return 0


def _cmd_test(args: argparse.Namespace, data_dir: Path | None) -> int:
    cfg = load_config(data_dir=data_dir)
    check_busy = not bool(args.force)
    engine_arg = getattr(args, "engine", "auto") or "auto"
    as_json = bool(getattr(args, "json", False))

    try:
        result = run_speedtest(config=cfg, check_busy=check_busy, preferred_engine=engine_arg)
    except Exception as exc:
        failed_result = SpeedTestResult(
            timestamp=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            download_mbps=0.0,
            upload_mbps=0.0,
            ping_ms=0.0,
            server_name="",
            connection_type=detect_connection_type(),
            skipped=True,
            skip_reason="test_failed",
            busy_mbps=0.0,
            engine="failed",
            jitter_ms=0.0,
            error=str(exc),
        )
        append_result(failed_result, data_dir=data_dir)
        if as_json:
            print(json.dumps({"ok": False, "error": str(exc), "result": failed_result.to_dict()}, indent=2))
        else:
            print(f"Speed test failed: {exc}", file=sys.stderr)
        return 1

    append_result(result, data_dir=data_dir)

    if result.skipped:
        if as_json:
            print(json.dumps({"ok": True, "result": result.to_dict()}, indent=2))
        elif result.skip_reason == "vpn_active":
            print(
                "Speed test skipped (vpn_active): active VPN tunnel detected so ISP measurements stay fair. "
                "Use `netupgrader test --force` to run anyway."
            )
        else:
            print(
                f"Speed test skipped ({result.skip_reason or 'network busy'}): "
                f"network traffic was {result.busy_mbps:.2f} Mbps "
                f"(threshold {cfg.busy_threshold_mbps:.1f} Mbps). "
                f"Use `netupgrader test --force` to run anyway."
            )
        return 0

    pct_note = ""
    if cfg.plan_download_mbps > 0:
        pct = (result.download_mbps / cfg.plan_download_mbps) * 100.0
        pct_note = f" ({pct:.1f}% of {cfg.plan_download_mbps:g} Mbps plan)"

    if not as_json:
        print(f"Download : {result.download_mbps:.2f} Mbps{pct_note}")
        print(f"Upload   : {result.upload_mbps:.2f} Mbps")
        jitter_note = f" (jitter {result.jitter_ms:.1f} ms)" if result.jitter_ms > 0 else ""
        print(f"Ping     : {result.ping_ms:.1f} ms{jitter_note}")
        print(f"Link     : {result.connection_type} | Server: {result.server_name or 'auto'}")

    results_window = load_results(
        data_dir=data_dir,
        days=cfg.evaluation_days,
        include_skipped=True,
    )
    summary = analyze_results(results_window, cfg, window_days=cfg.evaluation_days)

    if summary.should_complain:
        csv_path = export_spreadsheet(results_window, data_dir=data_dir)
        draft = build_complaint_draft(summary, cfg, attachment_path=csv_path)
        if cfg.confirm_before_send:
            save_pending_complaint(draft.to_dict(), data_dir=data_dir)
            if not as_json:
                print(
                    "\n[!] Fair-complaint criteria met! A polite draft with your CSV speed log is ready."
                )
                print("    Nothing was sent automatically. Review & confirm with: netupgrader complain")
        else:
            if cfg.email.enabled and draft.to_email:
                try:
                    send_complaint(draft, cfg, confirmed=True, data_dir=data_dir)
                    if not as_json:
                        print(f"\nComplaint email sent to {draft.to_email} with CSV speed log attached.")
                except MailerError as exc:
                    save_pending_complaint(draft.to_dict(), data_dir=data_dir)
                    if not as_json:
                        print(f"\nCould not send complaint email automatically ({exc}). Saved as pending draft.")
            else:
                save_pending_complaint(draft.to_dict(), data_dir=data_dir)
                if not as_json:
                    print(
                        "\n[!] Complaint criteria met, but email/provider address is not configured. Draft saved."
                    )
    elif summary.total_tests >= cfg.min_tests:
        clear_pending_complaint(data_dir=data_dir)

    if as_json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "result": result.to_dict(),
                    "summary": summary.to_dict(),
                },
                indent=2,
            )
        )

    return 0


def _cmd_status(args: argparse.Namespace, data_dir: Path | None) -> int:
    cfg = load_config(data_dir=data_dir)
    results = load_results(
        data_dir=data_dir,
        days=cfg.evaluation_days,
        include_skipped=True,
    )
    summary = analyze_results(results, cfg, window_days=cfg.evaluation_days)
    schedule = get_schedule_status()
    pending = load_pending_complaint(data_dir=data_dir)
    sent = load_sent_complaints(data_dir=data_dir)

    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "config": sanitize_config_dict(cfg),
                    "summary": summary.to_dict(),
                    "schedule": schedule,
                    "pending_complaint": pending,
                    "sent_complaints_count": len(sent),
                },
                indent=2,
            )
        )
        return 0

    print("NetUpgrader Status")
    print("=" * 54)
    print(f"Provider : {cfg.provider_name or '(not configured — run `netupgrader setup`)'}")
    if cfg.provider_email:
        print(f"Support  : {cfg.provider_email}")
    if cfg.plan_download_mbps > 0:
        print(f"Plan     : {cfg.plan_download_mbps:g} Mbps down / {cfg.plan_upload_mbps:g} Mbps up")
    else:
        print("Plan     : (not configured)")

    print(
        f"Window   : Last {summary.window_days} days "
        f"({summary.total_tests} completed / {cfg.min_tests} min, {summary.skipped_tests} skipped"
        + (f", {summary.failed_tests} failed)" if summary.failed_tests > 0 else ")")
    )

    if summary.total_tests > 0:
        pct_text = f" ({summary.download_pct_of_plan:.1f}% of plan)" if cfg.plan_download_mbps > 0 else ""
        print(f"Avg Down : {summary.avg_download_mbps:.2f} Mbps{pct_text}")
        jitter_text = f" (jitter {summary.avg_jitter_ms:.1f} ms)" if summary.avg_jitter_ms > 0 else ""
        print(f"Avg Up   : {summary.avg_upload_mbps:.2f} Mbps | Avg Ping: {summary.avg_ping_ms:.1f} ms{jitter_text}")
        print(
            f"Links    : {summary.wired_count} wired, {summary.wifi_count} Wi-Fi, "
            f"{summary.unknown_conn_count} unknown"
        )
        if summary.wifi_warning:
            print("Note     : Most tests were on Wi-Fi. Run some wired tests so your ISP cannot blame Wi-Fi.")
    else:
        print("Results  : No speed tests recorded yet. Run `netupgrader test` to start.")

    sched_label = "Installed" if schedule.get("installed") else "Not installed"
    print(f"Schedule : {sched_label} ({schedule.get('platform', 'unknown')})")

    if summary.should_complain:
        readiness = "READY TO COMPLAIN"
    elif summary.total_tests < cfg.min_tests:
        readiness = f"GATHERING DATA ({summary.total_tests}/{cfg.min_tests} tests)"
    else:
        readiness = "HEALTHY"
    print(f"Status   : {readiness}")
    for reason in summary.reasons:
        print(f"  - {reason}")

    if pending:
        print("\nPending complaint draft awaiting your confirmation (`netupgrader complain`).")
    if sent:
        print(f"Previously sent complaints: {len(sent)}")

    return 0


def _cmd_report(args: argparse.Namespace, data_dir: Path | None) -> int:
    cfg = load_config(data_dir=data_dir)
    days = max(1, int(args.days))
    as_json = bool(getattr(args, "json", False))
    scheduled = bool(getattr(args, "scheduled", False))

    all_recent = load_results(data_dir=data_dir, days=days * 2, include_skipped=True)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    current_results: list[SpeedTestResult] = []
    previous_results: list[SpeedTestResult] = []
    for item in all_recent:
        dt = _parse_iso_utc(item.timestamp)
        if dt is None or dt >= cutoff:
            current_results.append(item)
        else:
            previous_results.append(item)

    current_summary = analyze_results(current_results, cfg, window_days=days)
    previous_summary: AnalysisSummary | None = (
        analyze_results(previous_results, cfg, window_days=days) if previous_results else None
    )

    text_report = format_weekly_report_text(current_summary, cfg, previous_summary=previous_summary)
    html_report = format_weekly_report_html(current_summary, cfg, previous_summary=previous_summary)

    if scheduled:
        reports_dir = get_data_dir(data_dir) / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        (reports_dir / "latest_weekly_report.txt").write_text(text_report + "\n", encoding="utf-8")
        (reports_dir / "latest_weekly_report.html").write_text(html_report, encoding="utf-8")

    if as_json:
        print(
            json.dumps(
                {
                    "summary": current_summary.to_dict(),
                    "previous_summary": previous_summary.to_dict() if previous_summary else None,
                    "text": text_report,
                },
                indent=2,
            )
        )
    else:
        print(text_report)

    if args.email:
        if scheduled and (not cfg.email.enabled or not cfg.weekly_report_email):
            if not as_json:
                print("\nScheduled report saved locally; email delivery skipped per settings.")
            return 0

        to_addr = (cfg.email.from_address or cfg.email.username or "").strip()
        if not cfg.email.enabled or not to_addr:
            print("Cannot email report: configure SMTP email first via `netupgrader setup`.", file=sys.stderr)
            return 1
        subject = f"NetUpgrader Weekly Speed Report — {cfg.provider_name or 'Your ISP'}"
        try:
            send_email(
                cfg.email,
                to_address=to_addr,
                subject=subject,
                body_text=text_report,
                body_html=html_report,
            )
            if not as_json:
                print(f"\nWeekly report emailed to {to_addr}.")
        except MailerError as exc:
            print(f"Failed to email report: {exc}", file=sys.stderr)
            return 1

    return 0


def _cmd_complain(args: argparse.Namespace, data_dir: Path | None) -> int:
    cfg = load_config(data_dir=data_dir)
    results = load_results(
        data_dir=data_dir,
        days=cfg.evaluation_days,
        include_skipped=True,
    )
    summary = analyze_results(results, cfg, window_days=cfg.evaluation_days)
    csv_path = export_spreadsheet(results, data_dir=data_dir)
    draft = build_complaint_draft(summary, cfg, attachment_path=csv_path)

    print("ISP Complaint Draft")
    print("=" * 54)
    print(f"To         : {draft.to_email or '(not set — configure provider email first)'}")
    print(f"Subject    : {draft.subject}")
    print(f"Attachment : {draft.attachment_path}")
    print(f"Criteria   : {'MET' if summary.should_complain else 'NOT YET MET'}")
    for reason in summary.reasons:
        print(f"  - {reason}")
    print("-" * 54)
    print(draft.body)
    print("-" * 54)

    next_steps = get_next_steps(country=cfg.country or "US", provider_name=cfg.provider_name)
    if next_steps:
        print("Suggested Next Steps (manual — NetUpgrader never escalates automatically):")
        for step in next_steps:
            print(f"  * {step}")

    if args.dry_run:
        print("\nDry run — no email was sent.")
        return 0

    confirmed = False
    if args.yes:
        confirmed = True
    elif cfg.confirm_before_send:
        answer = input("\nSend this complaint email now? [y/N]: ").strip().lower()
        if answer in ("y", "yes"):
            confirmed = True
        else:
            save_pending_complaint(draft.to_dict(), data_dir=data_dir)
            print("Cancelled — no email was sent. Draft saved as pending.")
            return 0
    else:
        confirmed = True

    try:
        send_complaint(draft, cfg, confirmed=confirmed, data_dir=data_dir)
    except (PermissionError, MailerError) as exc:
        print(f"Could not send complaint: {exc}", file=sys.stderr)
        return 1

    print(f"Complaint email sent to {draft.to_email}.")
    return 0


def _cmd_schedule(args: argparse.Namespace, data_dir: Path | None) -> int:
    action = args.schedule_action
    if action == "install":
        if data_dir is not None:
            res = install_schedule(dry_run=bool(args.dry_run), data_dir=data_dir)
        else:
            res = install_schedule(dry_run=bool(args.dry_run))
        print(f"Platform : {res.get('platform')}")
        print(f"Installed: {res.get('installed')}")
        print(f"Details  : {res.get('details')}")
        return 0
    if action == "uninstall":
        res = uninstall_schedule(dry_run=bool(args.dry_run))
        print(f"Platform : {res.get('platform')}")
        print(f"Installed: {res.get('installed')}")
        print(f"Details  : {res.get('details')}")
        return 0
    status = get_schedule_status()
    print(f"Platform : {status.get('platform')}")
    print(f"Installed: {status.get('installed')}")
    print(f"Details  : {status.get('details')}")
    return 0


def _cmd_export(args: argparse.Namespace, data_dir: Path | None) -> int:
    days = int(args.days) if args.days else None
    results = load_results(data_dir=data_dir, days=days, include_skipped=True)
    dest = Path(args.output) if args.output else None
    out_path = export_spreadsheet(results, dest_path=dest, data_dir=data_dir)
    print(f"Exported {len(results)} test records to {out_path}")
    return 0


def _cmd_doctor(args: argparse.Namespace, data_dir: Path | None) -> int:
    resolved_dir = get_data_dir(data_dir)
    cfg_path = get_config_path(data_dir)
    has_cfg = config_exists(data_dir)
    cfg = load_config(data_dir=data_dir)
    all_rows = load_results(data_dir=data_dir, include_skipped=True)
    completed_count = sum(1 for r in all_rows if not r.skipped)
    failed_count = sum(1 for r in all_rows if r.skipped and r.skip_reason == "test_failed")
    skipped_count = sum(1 for r in all_rows if r.skipped and r.skip_reason != "test_failed")

    conn_type = detect_connection_type()
    speedtest_installed = importlib.util.find_spec("speedtest") is not None
    schedule = get_schedule_status()
    has_pw = bool(cfg.email.password or os.environ.get("NETUPGRADER_EMAIL_PASSWORD"))

    cfg_mode_ok = True
    if has_cfg and os.name != "nt":
        try:
            mode = cfg_path.stat().st_mode & 0o777
            cfg_mode_ok = (mode & 0o077) == 0
        except OSError:
            cfg_mode_ok = True

    checks = [
        {
            "name": "python",
            "ok": sys.version_info >= (3, 10),
            "detail": f"Python {sys.version.split()[0]} on {platform.system()} ({platform.machine()})",
        },
        {
            "name": "config",
            "ok": has_cfg and cfg.plan_download_mbps > 0 and cfg_mode_ok,
            "detail": (
                f"{cfg_path} ({'configured' if has_cfg else 'not created yet'}, "
                f"plan={cfg.plan_download_mbps:g} Mbps)"
                + ("" if cfg_mode_ok else " [permissions wider than 0600]")
            ),
        },
        {
            "name": "history",
            "ok": True,
            "detail": (
                f"{resolved_dir / 'history.csv'} "
                f"({completed_count} completed, {skipped_count} skipped, {failed_count} failed)"
            ),
        },
        {
            "name": "network",
            "ok": conn_type in {"wired", "wifi"},
            "detail": f"Active default route: {conn_type}"
            + (" (VPN active — automatic tests skip unless --force)" if conn_type == "vpn" and cfg.skip_on_vpn else ""),
        },
        {
            "name": "engines",
            "ok": True,
            "detail": (
                f"preferred={cfg.preferred_engine}; cloudflare=built-in; "
                f"speedtest-cli={'installed' if speedtest_installed else 'not installed (optional)'}"
            ),
        },
        {
            "name": "email",
            "ok": (not cfg.email.enabled) or bool(cfg.email.smtp_host and (cfg.email.from_address or cfg.email.username) and has_pw),
            "detail": (
                f"enabled ({cfg.email.smtp_host or 'missing host'})"
                if cfg.email.enabled
                else "disabled (optional — copy/mailto available in Web UI)"
            ),
        },
        {
            "name": "scheduler",
            "ok": bool(schedule.get("installed")),
            "detail": str(schedule.get("details") or schedule.get("platform") or "unknown"),
        },
    ]

    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "version": _get_version(),
                    "data_dir": str(resolved_dir),
                    "checks": checks,
                },
                indent=2,
            )
        )
        return 0

    print(f"NetUpgrader Doctor (v{_get_version()})")
    print("=" * 54)
    for item in checks:
        tag = "[OK]  " if item["ok"] else "[WARN]"
        print(f"{tag} {item['name']:<10} {item['detail']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="netupgrader",
        description="NetUpgrader — Open-source Internet Speed Watchdog.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {_get_version()}",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Override data directory (defaults to NETUPGRADER_HOME or ~/.netupgrader).",
    )

    subparsers = parser.add_subparsers(dest="command")

    ui_parser = subparsers.add_parser("ui", help="Launch the simple local Web UI.")
    ui_parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    ui_parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765).")
    ui_parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser.")

    subparsers.add_parser("setup", help="Run the interactive setup wizard.")

    test_parser = subparsers.add_parser("test", help="Run a single speed test and log the result.")
    test_parser.add_argument(
        "--force",
        action="store_true",
        help="Skip VPN and busy-network checks and run immediately.",
    )
    test_parser.add_argument(
        "--engine",
        choices=["auto", "cloudflare", "speedtest"],
        default="auto",
        help="Speed test engine to use (default: auto / config preference).",
    )
    test_parser.add_argument(
        "--json",
        action="store_true",
        help="Output result and summary as JSON.",
    )

    status_parser = subparsers.add_parser("status", help="Show speed summary, schedule status, and complaint readiness.")
    status_parser.add_argument("--json", action="store_true", help="Output status as JSON.")

    report_parser = subparsers.add_parser("report", help="Display (and optionally email) the weekly report.")
    report_parser.add_argument("--days", type=int, default=7, help="Number of days to summarize (default: 7).")
    report_parser.add_argument("--email", action="store_true", help="Also send the report via email.")
    report_parser.add_argument(
        "--scheduled",
        action="store_true",
        help="Run in scheduled mode (saves report locally and emails only if enabled in settings).",
    )
    report_parser.add_argument("--json", action="store_true", help="Output report summary as JSON.")

    complain_parser = subparsers.add_parser(
        "complain",
        help="Preview and (after confirmation) email a polite ISP speed complaint with CSV log.",
    )
    complain_parser.add_argument(
        "--yes",
        action="store_true",
        help="Confirm sending without interactive prompt.",
    )
    complain_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview the complaint draft without sending.",
    )

    sched_parser = subparsers.add_parser(
        "schedule",
        help="Manage hourly background speed checks & weekly reports.",
    )
    sched_parser.add_argument(
        "schedule_action",
        choices=["install", "uninstall", "status"],
        help="Action to perform on the OS scheduler.",
    )
    sched_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview scheduler changes without modifying OS state.",
    )

    export_parser = subparsers.add_parser("export", help="Export speed test history as a CSV spreadsheet.")
    export_parser.add_argument("--output", "-o", default="", help="Destination CSV file path.")
    export_parser.add_argument("--days", type=int, default=None, help="Limit export to last N days.")

    doctor_parser = subparsers.add_parser("doctor", help="Run system, network, and configuration diagnostics.")
    doctor_parser.add_argument("--json", action="store_true", help="Output diagnostics as JSON.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    data_dir: Path | None = args.data_dir

    if args.command is None:
        run_ui(data_dir=data_dir)
        return 0
    if args.command == "ui":
        run_ui(
            host=args.host,
            port=args.port,
            open_browser=not args.no_browser,
            data_dir=data_dir,
        )
        return 0
    if args.command == "setup":
        return _cmd_setup(args, data_dir)
    if args.command == "test":
        return _cmd_test(args, data_dir)
    if args.command == "status":
        return _cmd_status(args, data_dir)
    if args.command == "report":
        return _cmd_report(args, data_dir)
    if args.command == "complain":
        return _cmd_complain(args, data_dir)
    if args.command == "schedule":
        return _cmd_schedule(args, data_dir)
    if args.command == "export":
        return _cmd_export(args, data_dir)
    if args.command == "doctor":
        return _cmd_doctor(args, data_dir)

    parser.print_help()
    return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

"""Zero-dependency local Web UI server for NetUpgrader."""

from __future__ import annotations

import importlib.util
import json
import threading
import webbrowser
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from netupgrader import __version__
from netupgrader.analyzer import AnalysisSummary, analyze_results
from netupgrader.config import (
    ISP_DIRECTORY,
    Config,
    EmailConfig,
    get_data_dir,
    load_config,
    save_config,
)
from netupgrader.isp import ISPDetectionError, detect_isp
from netupgrader.mailer import SMTP_PRESETS, MailerError, send_complaint, send_email
from netupgrader.network import detect_connection_type
from netupgrader.reporter import (
    ComplaintDraft,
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

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_BODY_BYTES = 1_048_576  # 1 MiB
PASSWORD_MASK = "***"

STATIC_ROUTES: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}


def sanitize_config_dict(config: Config) -> dict[str, Any]:
    """Return config dictionary with email password masked and has_password flag."""
    data = config.to_dict()
    email = dict(data.get("email") or {})
    has_password = bool(email.get("password"))
    email["password"] = PASSWORD_MASK if has_password else ""
    email["has_password"] = has_password
    data["email"] = email
    return data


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


def _compute_weekly_summaries(
    config: Config,
    data_dir: Path | None,
    days: int = 7,
) -> tuple[AnalysisSummary, AnalysisSummary | None]:
    """Return (current_summary, previous_period_summary_or_None)."""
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

    current_summary = analyze_results(current_results, config, window_days=days)
    previous_summary: AnalysisSummary | None = None
    if previous_results:
        previous_summary = analyze_results(previous_results, config, window_days=days)
    return current_summary, previous_summary


def _parse_float(value: Any, field_name: str, minimum: float | None = None, maximum: float | None = None) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid number for {field_name}.") from exc
    if minimum is not None and num < minimum:
        raise ValueError(f"{field_name} must be at least {minimum}.")
    if maximum is not None and num > maximum:
        raise ValueError(f"{field_name} must be at most {maximum}.")
    return num


def _parse_int(value: Any, field_name: str, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid integer for {field_name}.") from exc
    if minimum is not None and num < minimum:
        raise ValueError(f"{field_name} must be at least {minimum}.")
    if maximum is not None and num > maximum:
        raise ValueError(f"{field_name} must be at most {maximum}.")
    return num


def _merge_config_payload(existing: Config, payload: dict[str, Any]) -> Config:
    """Validate and merge incoming JSON config payload into existing Config."""
    if not isinstance(payload, dict):
        raise ValueError("Configuration payload must be a JSON object.")

    merged = existing.to_dict()

    str_fields = (
        "provider_name",
        "provider_email",
        "detected_ip",
        "customer_name",
        "account_number",
        "country",
    )
    for key in str_fields:
        if key in payload and payload[key] is not None:
            merged[key] = str(payload[key]).strip()

    if "plan_download_mbps" in payload and payload["plan_download_mbps"] not in (None, ""):
        merged["plan_download_mbps"] = _parse_float(
            payload["plan_download_mbps"], "plan_download_mbps", minimum=0.0
        )
    if "plan_upload_mbps" in payload and payload["plan_upload_mbps"] not in (None, ""):
        merged["plan_upload_mbps"] = _parse_float(
            payload["plan_upload_mbps"], "plan_upload_mbps", minimum=0.0
        )
    if "evaluation_days" in payload and payload["evaluation_days"] not in (None, ""):
        merged["evaluation_days"] = _parse_int(
            payload["evaluation_days"], "evaluation_days", minimum=1, maximum=365
        )
    if "threshold_percent" in payload and payload["threshold_percent"] not in (None, ""):
        merged["threshold_percent"] = _parse_float(
            payload["threshold_percent"], "threshold_percent", minimum=1.0, maximum=100.0
        )
    if "min_tests" in payload and payload["min_tests"] not in (None, ""):
        merged["min_tests"] = _parse_int(
            payload["min_tests"], "min_tests", minimum=1, maximum=100_000
        )
    if "busy_threshold_mbps" in payload and payload["busy_threshold_mbps"] not in (None, ""):
        merged["busy_threshold_mbps"] = _parse_float(
            payload["busy_threshold_mbps"], "busy_threshold_mbps", minimum=0.0
        )

    for bool_key in ("confirm_before_send", "weekly_report_email", "setup_complete", "skip_on_vpn"):
        if bool_key in payload and payload[bool_key] is not None:
            merged[bool_key] = bool(payload[bool_key])

    if "preferred_engine" in payload and payload["preferred_engine"] is not None:
        eng = str(payload["preferred_engine"]).strip().lower()
        if eng == "speedtest-cli":
            eng = "speedtest"
        if eng not in {"auto", "cloudflare", "speedtest"}:
            raise ValueError("preferred_engine must be 'auto', 'cloudflare', or 'speedtest'.")
        merged["preferred_engine"] = eng

    if "email" in payload and isinstance(payload["email"], dict):
        incoming_email = payload["email"]
        email_dict = dict(merged.get("email") or {})
        existing_password = existing.email.password

        if "enabled" in incoming_email and incoming_email["enabled"] is not None:
            email_dict["enabled"] = bool(incoming_email["enabled"])
        for e_str in ("smtp_host", "username", "from_address"):
            if e_str in incoming_email and incoming_email[e_str] is not None:
                email_dict[e_str] = str(incoming_email[e_str]).strip()
        if "smtp_port" in incoming_email and incoming_email["smtp_port"] not in (None, ""):
            email_dict["smtp_port"] = _parse_int(
                incoming_email["smtp_port"], "email.smtp_port", minimum=1, maximum=65535
            )
        if "use_tls" in incoming_email and incoming_email["use_tls"] is not None:
            email_dict["use_tls"] = bool(incoming_email["use_tls"])
        if "use_ssl" in incoming_email and incoming_email["use_ssl"] is not None:
            email_dict["use_ssl"] = bool(incoming_email["use_ssl"])

        # Preserve existing password if omitted, None, or masked "***"
        if "password" not in incoming_email or incoming_email["password"] in (None, PASSWORD_MASK):
            email_dict["password"] = existing_password
        else:
            email_dict["password"] = str(incoming_email["password"])

        merged["email"] = email_dict

    return Config.from_dict(merged)


class NetUpgraderHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying the configured data_dir."""

    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_class: type[BaseHTTPRequestHandler],
        data_dir: Path | None = None,
    ) -> None:
        self.data_dir = data_dir
        super().__init__(server_address, handler_class)


class NetUpgraderRequestHandler(BaseHTTPRequestHandler):
    """HTTP handler serving the NetUpgrader Web UI and JSON API."""

    server: NetUpgraderHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep console output clean and quiet unless debugging.
        return

    @property
    def data_dir(self) -> Path | None:
        return self.server.data_dir

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if extra_headers:
            for key, val in extra_headers.items():
                self.send_header(key, val)
        self.end_headers()
        self.wfile.write(body)

    def _is_same_origin(self) -> bool:
        sec_fetch = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch == "cross-site":
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        origin_host = (urlparse(origin).hostname or "").lower()
        if origin_host in {"127.0.0.1", "localhost", "::1"}:
            return True
        host_header = (self.headers.get("Host") or "").strip()
        req_host = (urlparse(f"http://{host_header}").hostname or "").lower() if host_header else ""
        return bool(req_host and origin_host == req_host)

    def _send_json(self, status: int, payload: Any) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, raw, "application/json; charset=utf-8")

    def _read_json_body(self, required: bool = False) -> dict[str, Any]:
        length_header = self.headers.get("Content-Length")
        if not length_header:
            if required:
                raise ValueError("Request body is required.")
            return {}
        try:
            length = int(length_header)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header.") from exc
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError("Request body too large.")
        if length == 0:
            if required:
                raise ValueError("Request body is required.")
            return {}
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid JSON request body.") from exc
        if not isinstance(parsed, dict):
            raise ValueError("JSON body must be an object.")
        return parsed

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/favicon.ico":
            self._send_bytes(HTTPStatus.NO_CONTENT, b"", "image/x-icon")
            return

        if path in STATIC_ROUTES:
            filename, content_type = STATIC_ROUTES[path]
            file_path = STATIC_DIR / filename
            if not file_path.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Static asset {filename} not found."})
                return
            self._send_bytes(HTTPStatus.OK, file_path.read_bytes(), content_type)
            return

        try:
            if path == "/api/status":
                self._handle_status()
            elif path == "/api/diagnostics":
                self._handle_diagnostics()
            elif path == "/api/detect-isp":
                self._handle_detect_isp()
            elif path == "/api/history":
                self._handle_history(query)
            elif path == "/api/export.csv":
                self._handle_export_csv(query)
            elif path == "/api/report/weekly":
                self._handle_weekly_report(query)
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})
        except Exception as exc:  # pragma: no cover - defensive fallback
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        if not self._is_same_origin():
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin POST request blocked."})
            return

        parsed = urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/config":
                self._handle_save_config()
            elif path == "/api/test":
                self._handle_run_test()
            elif path == "/api/email/test":
                self._handle_email_test()
            elif path == "/api/report/weekly/email":
                self._handle_send_weekly_report_email()
            elif path == "/api/complaint/draft":
                self._handle_complaint_draft()
            elif path == "/api/complaint/send":
                self._handle_complaint_send()
            elif path == "/api/complaint/dismiss":
                self._handle_complaint_dismiss()
            elif path == "/api/schedule":
                self._handle_schedule()
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive fallback
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def _handle_status(self) -> None:
        config = load_config(data_dir=self.data_dir)
        results_14d = load_results(
            data_dir=self.data_dir,
            days=config.evaluation_days,
            include_skipped=True,
        )
        results_7d = load_results(
            data_dir=self.data_dir,
            days=7,
            include_skipped=True,
        )
        summary_14d = analyze_results(results_14d, config, window_days=config.evaluation_days)
        summary_7d = analyze_results(results_7d, config, window_days=7)
        schedule = get_schedule_status()
        pending_complaint = load_pending_complaint(data_dir=self.data_dir)
        sent_complaints = load_sent_complaints(data_dir=self.data_dir)
        next_steps = get_next_steps(
            country=config.country or "US",
            provider_name=config.provider_name,
        )

        self._send_json(
            HTTPStatus.OK,
            {
                "version": __version__,
                "connection_type": detect_connection_type(),
                "config": sanitize_config_dict(config),
                "summary_14d": summary_14d.to_dict(),
                "summary_7d": summary_7d.to_dict(),
                "schedule": schedule,
                "pending_complaint": pending_complaint,
                "sent_complaints": sent_complaints,
                "isp_directory": ISP_DIRECTORY,
                "smtp_presets": SMTP_PRESETS,
                "next_steps": next_steps,
            },
        )

    def _handle_diagnostics(self) -> None:
        all_rows = load_results(data_dir=self.data_dir, include_skipped=True)
        self._send_json(
            HTTPStatus.OK,
            {
                "version": __version__,
                "data_dir": str(get_data_dir(self.data_dir)),
                "connection_type": detect_connection_type(),
                "speedtest_cli_installed": importlib.util.find_spec("speedtest") is not None,
                "history_count": len(all_rows),
            },
        )

    def _handle_detect_isp(self) -> None:
        try:
            detection = detect_isp()
        except (ISPDetectionError, Exception) as exc:
            self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
            return
        self._send_json(HTTPStatus.OK, detection.to_dict())

    def _handle_save_config(self) -> None:
        payload = self._read_json_body(required=True)
        existing = load_config(data_dir=self.data_dir)
        updated = _merge_config_payload(existing, payload)
        save_config(updated, data_dir=self.data_dir)
        self._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "config": sanitize_config_dict(updated),
            },
        )

    def _handle_run_test(self) -> None:
        payload = self._read_json_body(required=False)
        check_busy = bool(payload.get("check_busy", False))
        config = load_config(data_dir=self.data_dir)

        try:
            if "preferred_engine" in payload and payload["preferred_engine"] is not None:
                result = run_speedtest(
                    config=config,
                    check_busy=check_busy,
                    preferred_engine=str(payload["preferred_engine"]),
                )
            else:
                result = run_speedtest(config=config, check_busy=check_busy)
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_GATEWAY, {"error": f"Speed test failed: {exc}"})
            return

        append_result(result, data_dir=self.data_dir)
        results_window = load_results(
            data_dir=self.data_dir,
            days=config.evaluation_days,
            include_skipped=True,
        )
        summary_14d = analyze_results(results_window, config, window_days=config.evaluation_days)

        pending = load_pending_complaint(data_dir=self.data_dir)
        if summary_14d.should_complain and config.confirm_before_send:
            csv_path = export_spreadsheet(results_window, data_dir=self.data_dir)
            draft = build_complaint_draft(summary_14d, config, attachment_path=csv_path)
            pending = draft.to_dict()
            save_pending_complaint(pending, data_dir=self.data_dir)
        elif not result.skipped and not summary_14d.should_complain and summary_14d.total_tests >= config.min_tests:
            clear_pending_complaint(data_dir=self.data_dir)
            pending = None

        self._send_json(
            HTTPStatus.OK,
            {
                "result": result.to_dict(),
                "summary_14d": summary_14d.to_dict(),
                "pending_complaint": pending,
            },
        )

    def _handle_email_test(self) -> None:
        payload = self._read_json_body(required=False)
        existing = load_config(data_dir=self.data_dir)
        email_payload = payload.get("email") if isinstance(payload.get("email"), dict) else payload
        merged = _merge_config_payload(existing, {"email": email_payload}) if email_payload else existing
        to_email = str(
            payload.get("to_email")
            or merged.email.from_address
            or merged.email.username
            or ""
        ).strip()
        if not to_email:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "Enter your email/username or from address first."},
            )
            return
        try:
            send_email(
                merged.email,
                to_address=to_email,
                subject="NetUpgrader SMTP Test",
                body_text=(
                    "Your NetUpgrader email settings are working!\n\n"
                    "Weekly speed reports and confirmed ISP complaints can now be delivered from this address."
                ),
            )
        except MailerError as exc:
            self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
            return
        self._send_json(HTTPStatus.OK, {"ok": True, "to": to_email})

    def _handle_complaint_dismiss(self) -> None:
        clear_pending_complaint(data_dir=self.data_dir)
        self._send_json(HTTPStatus.OK, {"ok": True})

    def _handle_history(self, query: dict[str, list[str]]) -> None:
        days: int | None = None
        if "days" in query and query["days"]:
            try:
                days = max(1, int(query["days"][0]))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid days parameter."})
                return

        limit: int | None = None
        if "limit" in query and query["limit"]:
            try:
                limit = max(1, int(query["limit"][0]))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid limit parameter."})
                return

        results = load_results(data_dir=self.data_dir, days=days, include_skipped=True)
        if limit is not None and len(results) > limit:
            results = results[-limit:]

        self._send_json(
            HTTPStatus.OK,
            {"results": [item.to_dict() for item in results]},
        )

    def _handle_export_csv(self, query: dict[str, list[str]]) -> None:
        days: int | None = None
        if "days" in query and query["days"]:
            try:
                days = max(1, int(query["days"][0]))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid days parameter."})
                return

        results = load_results(data_dir=self.data_dir, days=days, include_skipped=True)
        export_path = export_spreadsheet(results, data_dir=self.data_dir)
        data = export_path.read_bytes()
        self._send_bytes(
            HTTPStatus.OK,
            data,
            "text/csv; charset=utf-8",
            extra_headers={
                "Content-Disposition": 'attachment; filename="netupgrader-speed-log.csv"',
            },
        )

    def _handle_weekly_report(self, query: dict[str, list[str]]) -> None:
        days = 7
        if "days" in query and query["days"]:
            try:
                days = max(1, int(query["days"][0]))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid days parameter."})
                return

        config = load_config(data_dir=self.data_dir)
        current_summary, previous_summary = _compute_weekly_summaries(
            config=config,
            data_dir=self.data_dir,
            days=days,
        )
        text = format_weekly_report_text(current_summary, config, previous_summary=previous_summary)
        html = format_weekly_report_html(current_summary, config, previous_summary=previous_summary)
        next_steps = get_next_steps(
            country=config.country or "US",
            provider_name=config.provider_name,
        )
        self._send_json(
            HTTPStatus.OK,
            {
                "text": text,
                "html": html,
                "summary": current_summary.to_dict(),
                "next_steps": next_steps,
            },
        )

    def _handle_send_weekly_report_email(self) -> None:
        payload = self._read_json_body(required=False)
        config = load_config(data_dir=self.data_dir)
        days = int(payload.get("days", 7)) if payload.get("days") else 7
        to_email = str(
            payload.get("to_email")
            or config.email.from_address
            or config.email.username
            or ""
        ).strip()

        if not config.email.enabled:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "Email is not enabled. Enable SMTP settings first."},
            )
            return
        if not to_email:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "No recipient email address configured."},
            )
            return

        current_summary, previous_summary = _compute_weekly_summaries(
            config=config,
            data_dir=self.data_dir,
            days=days,
        )
        text = format_weekly_report_text(current_summary, config, previous_summary=previous_summary)
        html = format_weekly_report_html(current_summary, config, previous_summary=previous_summary)
        provider_label = config.provider_name or "Your ISP"
        subject = f"NetUpgrader Weekly Speed Report — {provider_label}"

        try:
            send_email(
                config.email,
                to_address=to_email,
                subject=subject,
                body_text=text,
                body_html=html,
            )
        except MailerError as exc:
            self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
            return

        self._send_json(HTTPStatus.OK, {"ok": True, "to": to_email, "subject": subject})

    def _handle_complaint_draft(self) -> None:
        payload = self._read_json_body(required=False)
        config = load_config(data_dir=self.data_dir)
        results = load_results(
            data_dir=self.data_dir,
            days=config.evaluation_days,
            include_skipped=True,
        )
        summary = analyze_results(results, config, window_days=config.evaluation_days)
        csv_path = export_spreadsheet(results, data_dir=self.data_dir)
        draft = build_complaint_draft(summary, config, attachment_path=csv_path)

        if payload.get("save_pending") or (summary.should_complain and config.confirm_before_send):
            save_pending_complaint(draft.to_dict(), data_dir=self.data_dir)

        self._send_json(
            HTTPStatus.OK,
            {
                "draft": draft.to_dict(),
                "should_complain": summary.should_complain,
                "reasons": summary.reasons,
                "attachment_filename": csv_path.name,
            },
        )

    def _handle_complaint_send(self) -> None:
        payload = self._read_json_body(required=True)
        confirmed = bool(payload.get("confirmed", False))
        config = load_config(data_dir=self.data_dir)

        results = load_results(
            data_dir=self.data_dir,
            days=config.evaluation_days,
            include_skipped=True,
        )
        summary = analyze_results(results, config, window_days=config.evaluation_days)
        csv_path = export_spreadsheet(results, data_dir=self.data_dir)

        pending_dict = load_pending_complaint(data_dir=self.data_dir)
        if pending_dict:
            draft = ComplaintDraft.from_dict(pending_dict)
            if not draft.attachment_path or not Path(draft.attachment_path).is_file():
                draft.attachment_path = str(csv_path)
        else:
            draft = build_complaint_draft(summary, config, attachment_path=csv_path)

        if payload.get("subject") is not None:
            draft.subject = str(payload["subject"]).strip()
        if payload.get("body") is not None:
            draft.body = str(payload["body"])
        if payload.get("to_email") is not None:
            draft.to_email = str(payload["to_email"]).strip()

        try:
            record = send_complaint(
                draft,
                config,
                confirmed=confirmed,
                data_dir=self.data_dir,
            )
        except PermissionError as exc:
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {"error": str(exc), "confirmation_required": True},
            )
            return
        except MailerError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        self._send_json(HTTPStatus.OK, {"ok": True, "record": record})

    def _handle_schedule(self) -> None:
        payload = self._read_json_body(required=True)
        action = str(payload.get("action", "")).strip().lower()
        dry_run = bool(payload.get("dry_run", False))

        if action == "install":
            result = install_schedule(dry_run=dry_run)
        elif action == "uninstall":
            result = uninstall_schedule(dry_run=dry_run)
        else:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "action must be 'install' or 'uninstall'."},
            )
            return

        status = get_schedule_status()
        self._send_json(HTTPStatus.OK, {"ok": True, "result": result, "schedule": status})


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    data_dir: Path | None = None,
) -> ThreadingHTTPServer:
    """Create a configured ThreadingHTTPServer for the NetUpgrader Web UI."""
    return NetUpgraderHTTPServer((host, port), NetUpgraderRequestHandler, data_dir=data_dir)


def run_ui(
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    data_dir: Path | None = None,
) -> None:
    """Run the local NetUpgrader Web UI until interrupted."""
    try:
        server = create_server(host=host, port=port, data_dir=data_dir)
    except OSError:
        if port != 8765:
            raise
        server = create_server(host=host, port=0, data_dir=data_dir)
        print(f"Port {port} is busy; using available port {server.server_address[1]} instead.")
    actual_host, actual_port = server.server_address[:2]
    url = f"http://{actual_host}:{actual_port}"
    print(f"NetUpgrader Web UI running at {url}")
    print("Press Ctrl+C to stop.")

    timer: threading.Timer | None = None
    if open_browser:
        timer = threading.Timer(0.4, webbrowser.open, args=(url,))
        timer.daemon = True
        timer.start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping NetUpgrader Web UI.")
    finally:
        if timer is not None:
            timer.cancel()
        server.server_close()

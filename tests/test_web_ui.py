"""Unit tests for the local NetUpgrader Web UI server and REST API."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from netupgrader.config import Config, EmailConfig, load_config, save_config
from netupgrader.isp import ISPDetection, ISPDetectionError
from netupgrader.speedtest_runner import SpeedTestResult
from netupgrader.storage import append_result, load_pending_complaint, load_sent_complaints
from netupgrader.web_ui import create_server


def _make_result(
    download: float = 110.0,
    upload: float = 18.0,
    ping: float = 14.0,
    conn: str = "wired",
    skipped: bool = False,
    hours_ago: int = 0,
) -> SpeedTestResult:
    ts = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return SpeedTestResult(
        timestamp=ts,
        download_mbps=download,
        upload_mbps=upload,
        ping_ms=ping,
        server_name="Cloudflare Test",
        connection_type=conn,
        skipped=skipped,
        skip_reason="network_busy" if skipped else "",
        busy_mbps=11.0 if skipped else 0.0,
        engine="cloudflare",
    )


class WebUITests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self._env_patcher = mock.patch.dict(os.environ, {"NETUPGRADER_HOME": str(self.tmp_path)})
        self._env_patcher.start()

        self.server = create_server(host="127.0.0.1", port=0, data_dir=self.tmp_path)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=3)
        self._env_patcher.stop()
        self._tmp.cleanup()

    def _request(
        self,
        path: str,
        method: str = "GET",
        json_body: dict | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        data = None
        headers = dict(extra_headers or {})
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, dict(exc.headers), exc.read()
            finally:
                exc.close()

    def _json_request(
        self,
        path: str,
        method: str = "GET",
        json_body: dict | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict]:
        status, _, raw = self._request(path, method=method, json_body=json_body, extra_headers=extra_headers)
        return status, json.loads(raw.decode("utf-8"))

    def test_static_assets_served(self) -> None:
        status, headers, body = self._request("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertIn(b"NetUpgrader", body)
        self.assertIn(b"Run Speed Test Now", body)

        status_css, headers_css, body_css = self._request("/styles.css")
        self.assertEqual(status_css, 200)
        self.assertIn("text/css", headers_css.get("Content-Type", ""))
        self.assertIn(b".app-shell", body_css)

        status_js, headers_js, body_js = self._request("/app.js")
        self.assertEqual(status_js, 200)
        self.assertIn("javascript", headers_js.get("Content-Type", ""))
        self.assertIn(b"/api/status", body_js)

        status_ico, _, _ = self._request("/favicon.ico")
        self.assertEqual(status_ico, 204)

    def test_status_masks_password_and_returns_expected_keys(self) -> None:
        cfg = Config(
            provider_name="Comcast / Xfinity",
            provider_email="we_can_help@cable.comcast.com",
            plan_download_mbps=300.0,
            plan_upload_mbps=20.0,
            setup_complete=True,
            email=EmailConfig(
                enabled=True,
                smtp_host="smtp.gmail.com",
                smtp_port=587,
                username="tester@gmail.com",
                password="super-secret-password",
                from_address="tester@gmail.com",
            ),
        )
        save_config(cfg, data_dir=self.tmp_path)

        with (
            mock.patch(
                "netupgrader.web_ui.get_schedule_status",
                return_value={"platform": "macos", "installed": False, "details": "Not installed"},
            ),
            mock.patch(
                "netupgrader.web_ui.detect_connection_type",
                return_value="wired",
            ),
        ):
            status, data = self._json_request("/api/status")

        self.assertEqual(status, 200)
        for key in (
            "version",
            "connection_type",
            "config",
            "summary_14d",
            "summary_7d",
            "schedule",
            "pending_complaint",
            "sent_complaints",
            "isp_directory",
            "smtp_presets",
            "next_steps",
        ):
            self.assertIn(key, data)

        self.assertEqual(data["connection_type"], "wired")
        self.assertEqual(data["config"]["email"]["password"], "***")
        self.assertTrue(data["config"]["email"]["has_password"])
        self.assertGreaterEqual(len(data["isp_directory"]), 18)
        self.assertIn("gmail", data["smtp_presets"])

    def test_save_config_preserves_password_and_validates(self) -> None:
        cfg = Config(
            provider_name="AT&T",
            plan_download_mbps=100.0,
            email=EmailConfig(enabled=True, username="u@example.com", password="original-pw"),
        )
        save_config(cfg, data_dir=self.tmp_path)

        # Updating without password or with "***" keeps original password
        status, body = self._json_request(
            "/api/config",
            method="POST",
            json_body={
                "provider_name": "AT&T Fiber",
                "plan_download_mbps": 500,
                "setup_complete": True,
                "email": {
                    "enabled": True,
                    "username": "u@example.com",
                    "password": "***",
                },
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["config"]["email"]["password"], "***")
        self.assertTrue(body["config"]["email"]["has_password"])
        self.assertEqual(load_config(self.tmp_path).email.password, "original-pw")

        # Updating with a new password replaces it
        status2, _ = self._json_request(
            "/api/config",
            method="POST",
            json_body={"email": {"password": "updated-pw"}},
        )
        self.assertEqual(status2, 200)
        self.assertEqual(load_config(self.tmp_path).email.password, "updated-pw")

        # Invalid field rejected with 400
        bad_status, bad_body = self._json_request(
            "/api/config",
            method="POST",
            json_body={"threshold_percent": 250},
        )
        self.assertEqual(bad_status, 400)
        self.assertIn("error", bad_body)

    def test_detect_isp_success_and_502_error(self) -> None:
        fake = ISPDetection(
            ip="73.5.6.7",
            raw_org="AS7922 Comcast Cable",
            provider_name="Comcast / Xfinity",
            suggested_email="we_can_help@cable.comcast.com",
            country="US",
            city="Seattle",
            region="WA",
        )
        with mock.patch("netupgrader.web_ui.detect_isp", return_value=fake):
            status, data = self._json_request("/api/detect-isp")
        self.assertEqual(status, 200)
        self.assertEqual(data["provider_name"], "Comcast / Xfinity")
        self.assertEqual(data["ip"], "73.5.6.7")

        with mock.patch("netupgrader.web_ui.detect_isp", side_effect=ISPDetectionError("offline")):
            err_status, err_data = self._json_request("/api/detect-isp")
        self.assertEqual(err_status, 502)
        self.assertIn("offline", err_data["error"])

    def test_run_test_history_export_and_pending_complaint(self) -> None:
        cfg = Config(
            provider_name="Spectrum",
            provider_email="support@spectrum.example.com",
            plan_download_mbps=200.0,
            plan_upload_mbps=20.0,
            min_tests=2,
            threshold_percent=80.0,
            confirm_before_send=True,
        )
        save_config(cfg, data_dir=self.tmp_path)
        append_result(_make_result(download=90.0, upload=10.0, hours_ago=2), data_dir=self.tmp_path)

        slow = _make_result(download=95.0, upload=9.0, hours_ago=0)
        with mock.patch("netupgrader.web_ui.run_speedtest", return_value=slow):
            status, data = self._json_request("/api/test", method="POST", json_body={"check_busy": False})

        self.assertEqual(status, 200)
        self.assertEqual(data["result"]["download_mbps"], 95.0)
        self.assertTrue(data["summary_14d"]["should_complain"])
        self.assertIsNotNone(data["pending_complaint"])
        self.assertIsNotNone(load_pending_complaint(self.tmp_path))

        # History endpoint
        h_status, h_data = self._json_request("/api/history?limit=10")
        self.assertEqual(h_status, 200)
        self.assertEqual(len(h_data["results"]), 2)

        # CSV export endpoint
        csv_status, csv_headers, csv_bytes = self._request("/api/export.csv")
        self.assertEqual(csv_status, 200)
        self.assertIn("text/csv", csv_headers.get("Content-Type", ""))
        self.assertIn("attachment", csv_headers.get("Content-Disposition", ""))
        csv_text = csv_bytes.decode("utf-8-sig")
        self.assertIn("Download (Mbps)", csv_text)
        self.assertIn("95.0", csv_text)

    def test_weekly_report_and_email_endpoint(self) -> None:
        cfg = Config(
            provider_name="Verizon Fios",
            plan_download_mbps=300.0,
            plan_upload_mbps=300.0,
            email=EmailConfig(enabled=False),
        )
        save_config(cfg, data_dir=self.tmp_path)
        append_result(_make_result(download=290.0, upload=285.0, hours_ago=1), data_dir=self.tmp_path)

        status, data = self._json_request("/api/report/weekly")
        self.assertEqual(status, 200)
        self.assertIn("text", data)
        self.assertIn("html", data)
        self.assertIn("summary", data)
        self.assertIn("Verizon Fios", data["text"])

        # Email disabled -> 400
        err_status, _ = self._json_request("/api/report/weekly/email", method="POST", json_body={})
        self.assertEqual(err_status, 400)

        # Enable email & mock send_email -> 200
        cfg.email = EmailConfig(
            enabled=True,
            smtp_host="smtp.gmail.com",
            smtp_port=587,
            username="me@gmail.com",
            password="pw",
            from_address="me@gmail.com",
        )
        save_config(cfg, data_dir=self.tmp_path)
        with mock.patch("netupgrader.web_ui.send_email") as send_mock:
            ok_status, ok_data = self._json_request("/api/report/weekly/email", method="POST", json_body={})
        self.assertEqual(ok_status, 200)
        self.assertTrue(ok_data["ok"])
        send_mock.assert_called_once()

    def test_complaint_draft_and_mandatory_confirmation_guard(self) -> None:
        cfg = Config(
            provider_name="Comcast / Xfinity",
            provider_email="support@comcast.example.com",
            plan_download_mbps=200.0,
            plan_upload_mbps=20.0,
            min_tests=2,
            confirm_before_send=True,
            email=EmailConfig(
                enabled=True,
                smtp_host="smtp.gmail.com",
                smtp_port=587,
                username="me@gmail.com",
                password="secret",
                from_address="me@gmail.com",
            ),
        )
        save_config(cfg, data_dir=self.tmp_path)
        append_result(_make_result(download=90.0, hours_ago=3), data_dir=self.tmp_path)
        append_result(_make_result(download=85.0, hours_ago=1), data_dir=self.tmp_path)

        d_status, d_data = self._json_request("/api/complaint/draft", method="POST", json_body={})
        self.assertEqual(d_status, 200)
        self.assertTrue(d_data["should_complain"])
        self.assertIn("draft", d_data)
        self.assertTrue(d_data["attachment_filename"].endswith(".csv"))

        # Sending WITHOUT confirmation MUST fail with 403 and NOT invoke SMTP!
        with mock.patch("netupgrader.mailer.send_email") as smtp_mock:
            s_status, s_data = self._json_request(
                "/api/complaint/send",
                method="POST",
                json_body={"confirmed": False},
            )
        self.assertEqual(s_status, 403)
        self.assertTrue(s_data["confirmation_required"])
        smtp_mock.assert_not_called()

        # Sending WITH confirmation succeeds and records sent complaint
        with mock.patch("netupgrader.mailer.send_email") as smtp_mock:
            ok_status, ok_data = self._json_request(
                "/api/complaint/send",
                method="POST",
                json_body={
                    "confirmed": True,
                    "to_email": "custom-support@comcast.example.com",
                    "subject": "Custom Subject",
                    "body": "Polite edited body.",
                },
            )
        self.assertEqual(ok_status, 200)
        self.assertTrue(ok_data["ok"])
        smtp_mock.assert_called_once()
        self.assertEqual(smtp_mock.call_args.kwargs["to_address"], "custom-support@comcast.example.com")
        self.assertEqual(smtp_mock.call_args.kwargs["subject"], "Custom Subject")
        self.assertIsNone(load_pending_complaint(self.tmp_path))
        sent = load_sent_complaints(self.tmp_path)
        self.assertEqual(len(sent), 1)

    def test_schedule_endpoint(self) -> None:
        with (
            mock.patch(
                "netupgrader.web_ui.install_schedule",
                return_value={"platform": "macos", "installed": True, "details": "Installed"},
            ) as inst_mock,
            mock.patch(
                "netupgrader.web_ui.uninstall_schedule",
                return_value={"platform": "macos", "installed": False, "details": "Removed"},
            ) as uninst_mock,
            mock.patch(
                "netupgrader.web_ui.get_schedule_status",
                return_value={"platform": "macos", "installed": True, "details": "Installed"},
            ),
        ):
            st1, body1 = self._json_request("/api/schedule", method="POST", json_body={"action": "install"})
            self.assertEqual(st1, 200)
            self.assertTrue(body1["ok"])
            inst_mock.assert_called_once()

            st2, body2 = self._json_request("/api/schedule", method="POST", json_body={"action": "uninstall"})
            self.assertEqual(st2, 200)
            self.assertTrue(body2["ok"])
            uninst_mock.assert_called_once()

        bad_st, _ = self._json_request("/api/schedule", method="POST", json_body={"action": "bogus"})
        self.assertEqual(bad_st, 400)

    def test_unknown_route_returns_404(self) -> None:
        status, data = self._json_request("/api/does-not-exist")
        self.assertEqual(status, 404)
        self.assertIn("error", data)

    def test_cross_origin_post_blocked_and_same_origin_allowed(self) -> None:
        bad_status, bad_data = self._json_request(
            "/api/config",
            method="POST",
            json_body={"provider_name": "Evil"},
            extra_headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(bad_status, 403)
        self.assertIn("Cross-origin", bad_data["error"])

        ok_status, ok_data = self._json_request(
            "/api/config",
            method="POST",
            json_body={"provider_name": "Sonic", "preferred_engine": "cloudflare", "skip_on_vpn": False},
            extra_headers={"Origin": self.base_url},
        )
        self.assertEqual(ok_status, 200)
        self.assertEqual(ok_data["config"]["preferred_engine"], "cloudflare")
        self.assertFalse(ok_data["config"]["skip_on_vpn"])

        inv_status, _ = self._json_request(
            "/api/config",
            method="POST",
            json_body={"preferred_engine": "bogus"},
        )
        self.assertEqual(inv_status, 400)

    def test_diagnostics_email_test_and_complaint_dismiss(self) -> None:
        with mock.patch("netupgrader.web_ui.detect_connection_type", return_value="wired"):
            d_status, d_data = self._json_request("/api/diagnostics")
        self.assertEqual(d_status, 200)
        self.assertEqual(d_data["version"], "0.2.0")
        self.assertEqual(d_data["connection_type"], "wired")

        save_config(
            Config(
                email=EmailConfig(
                    enabled=True,
                    smtp_host="smtp.gmail.com",
                    smtp_port=587,
                    username="me@gmail.com",
                    password="secret",
                    from_address="me@gmail.com",
                )
            ),
            data_dir=self.tmp_path,
        )
        with mock.patch("netupgrader.web_ui.send_email") as send_mock:
            e_status, e_data = self._json_request("/api/email/test", method="POST", json_body={})
        self.assertEqual(e_status, 200)
        self.assertTrue(e_data["ok"])
        send_mock.assert_called_once()

        from netupgrader.storage import save_pending_complaint

        save_pending_complaint({"subject": "Slow"}, data_dir=self.tmp_path)
        self.assertIsNotNone(load_pending_complaint(self.tmp_path))
        dis_status, dis_data = self._json_request("/api/complaint/dismiss", method="POST", json_body={})
        self.assertEqual(dis_status, 200)
        self.assertTrue(dis_data["ok"])
        self.assertIsNone(load_pending_complaint(self.tmp_path))


if __name__ == "__main__":
    unittest.main()

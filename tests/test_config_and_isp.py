"""Unit tests for netupgrader.config, netupgrader.isp, and netupgrader.storage."""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import netupgrader
from netupgrader.config import (
    ISP_DIRECTORY,
    Config,
    EmailConfig,
    config_exists,
    find_isp_entry,
    get_data_dir,
    load_config,
    save_config,
)
from netupgrader.isp import (
    ISPDetection,
    ISPDetectionError,
    clean_provider_name,
    detect_isp,
    detect_isp_safe,
)
from netupgrader.speedtest_runner import SpeedTestResult
from netupgrader.storage import (
    CSV_FIELDS,
    append_result,
    clear_pending_complaint,
    export_spreadsheet,
    get_history_path,
    load_pending_complaint,
    load_results,
    load_sent_complaints,
    record_sent_complaint,
    save_pending_complaint,
)


class _FakeHTTPResponse:
    def __init__(self, body: str | bytes, headers: dict[str, str] | None = None) -> None:
        self._data = body.encode("utf-8") if isinstance(body, str) else body
        self.headers = headers or {}

    def read(self, size: int = -1) -> bytes:
        if size == -1:
            out, self._data = self._data, b""
            return out
        out, self._data = self._data[:size], self._data[size:]
        return out

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


class TestConfigAndDirectory(unittest.TestCase):
    def test_version_defined(self) -> None:
        self.assertEqual(netupgrader.__version__, "0.2.0")

    def test_isp_directory_schema_and_size(self) -> None:
        self.assertGreaterEqual(len(ISP_DIRECTORY), 18)
        required_keys = {
            "name",
            "aliases",
            "support_email",
            "country",
            "escalation_label",
            "escalation_url",
        }
        for entry in ISP_DIRECTORY:
            self.assertTrue(required_keys.issubset(entry.keys()))
            self.assertIsInstance(entry["aliases"], list)
            self.assertTrue(entry["aliases"])
            self.assertIn("@", entry["support_email"])
            self.assertTrue(entry["escalation_url"].startswith("https://"))

    def test_find_isp_entry_matching(self) -> None:
        comcast = find_isp_entry("Comcast Cable Communications, LLC")
        self.assertIsNotNone(comcast)
        assert comcast is not None
        self.assertEqual(comcast["name"], "Comcast / Xfinity")

        spectrum = find_isp_entry("charter communications inc")
        self.assertIsNotNone(spectrum)
        assert spectrum is not None
        self.assertEqual(spectrum["name"], "Spectrum / Charter")

        bt = find_isp_entry("BT")
        self.assertIsNotNone(bt)
        assert bt is not None
        self.assertEqual(bt["name"], "BT Broadband")

        # Word-boundary protection: "subtle" must NOT match "bt"
        self.assertIsNone(find_isp_entry("Subtle Fiber Networks"))
        self.assertIsNone(find_isp_entry(""))

        # New v0.2.0 directory entries & word-boundary check for Free (Iliad)
        self.assertEqual(find_isp_entry("Astound Broadband")["name"], "Astound Broadband")
        self.assertEqual(find_isp_entry("Telstra Internet")["name"], "Telstra")
        self.assertEqual(find_isp_entry("Videotron Ltee")["name"], "Videotron")
        self.assertEqual(find_isp_entry("Proxad / Freebox")["name"], "Free (Iliad)")
        self.assertIsNone(find_isp_entry("Toll Free Fiber"))

    def test_get_data_dir_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            explicit = Path(tmp) / "explicit"
            env_dir = Path(tmp) / "from_env"
            with mock.patch.dict(os.environ, {"NETUPGRADER_HOME": str(env_dir)}, clear=False):
                self.assertEqual(get_data_dir(explicit), explicit)
                self.assertEqual(get_data_dir(), env_dir)
            with mock.patch.dict(os.environ, {"NETUPGRADER_HOME": ""}, clear=False):
                self.assertEqual(get_data_dir(), Path.home() / ".netupgrader")

    def test_config_roundtrip_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            self.assertFalse(config_exists(data_dir))
            default_cfg = load_config(data_dir)
            self.assertEqual(default_cfg.evaluation_days, 14)
            self.assertEqual(default_cfg.threshold_percent, 80.0)
            self.assertEqual(default_cfg.min_tests, 200)
            self.assertTrue(default_cfg.confirm_before_send)
            self.assertEqual(default_cfg.busy_threshold_mbps, 5.0)
            self.assertFalse(default_cfg.setup_complete)

            cfg = Config(
                provider_name="Comcast / Xfinity",
                provider_email="we_can_help@cable.comcast.com",
                detected_ip="73.1.2.3",
                plan_download_mbps=500.0,
                plan_upload_mbps=35.0,
                evaluation_days=14,
                threshold_percent=80.0,
                min_tests=200,
                confirm_before_send=True,
                busy_threshold_mbps=6.5,
                weekly_report_email=True,
                customer_name="Alex Doe",
                account_number="1234-5678",
                country="US",
                setup_complete=True,
                email=EmailConfig(
                    enabled=True,
                    smtp_host="smtp.gmail.com",
                    smtp_port=587,
                    use_tls=True,
                    use_ssl=False,
                    username="alex@example.com",
                    password="app-password",
                    from_address="alex@example.com",
                ),
            )
            saved_path = save_config(cfg, data_dir)
            self.assertTrue(saved_path.is_file())
            self.assertTrue(config_exists(data_dir))

            loaded = load_config(data_dir)
            self.assertEqual(loaded, cfg)
            self.assertEqual(loaded.to_dict(), cfg.to_dict())

    def test_config_from_dict_tolerates_extra_keys_and_strings(self) -> None:
        cfg = Config.from_dict(
            {
                "provider_name": "Starlink",
                "plan_download_mbps": "150",
                "confirm_before_send": "false",
                "skip_on_vpn": "false",
                "preferred_engine": "cloudflare",
                "unknown_future_field": 999,
                "email": {"enabled": "true", "smtp_port": "465", "use_ssl": True},
            }
        )
        self.assertEqual(cfg.provider_name, "Starlink")
        self.assertEqual(cfg.plan_download_mbps, 150.0)
        self.assertFalse(cfg.confirm_before_send)
        self.assertFalse(cfg.skip_on_vpn)
        self.assertEqual(cfg.preferred_engine, "cloudflare")
        self.assertTrue(cfg.email.enabled)
        self.assertEqual(cfg.email.smtp_port, 465)
        self.assertTrue(cfg.email.use_ssl)
        self.assertEqual(Config.from_dict({"preferred_engine": "invalid"}).preferred_engine, "auto")


class TestISPDetection(unittest.TestCase):
    def test_clean_provider_name(self) -> None:
        self.assertEqual(
            clean_provider_name("AS7922 Comcast Cable Communications, LLC"),
            "Comcast / Xfinity",
        )
        self.assertEqual(
            clean_provider_name("as20115 Charter Communications Inc"),
            "Spectrum / Charter",
        )
        self.assertEqual(
            clean_provider_name("AS99999 Local Municipal Fiber Co."),
            "Local Municipal Fiber Co.",
        )
        self.assertEqual(clean_provider_name(""), "")

    def test_detect_isp_primary_ipinfo(self) -> None:
        payload = json.dumps(
            {
                "ip": "73.10.20.30",
                "org": "AS7922 Comcast Cable Communications, LLC",
                "country": "US",
                "city": "Chicago",
                "region": "Illinois",
            }
        )
        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(payload)):
            det = detect_isp(timeout=3.0)
        self.assertIsInstance(det, ISPDetection)
        self.assertEqual(det.ip, "73.10.20.30")
        self.assertEqual(det.provider_name, "Comcast / Xfinity")
        self.assertEqual(det.suggested_email, "we_can_help@cable.comcast.com")
        self.assertEqual(det.country, "US")
        self.assertEqual(det.city, "Chicago")
        self.assertEqual(det.region, "Illinois")
        self.assertEqual(det.source, "ipinfo.io")
        self.assertEqual(det.to_dict()["provider_name"], "Comcast / Xfinity")

    def test_detect_isp_fallback_to_ip_api(self) -> None:
        ip_api_payload = json.dumps(
            {
                "status": "success",
                "query": "99.88.77.66",
                "isp": "Rogers Communications Canada Inc.",
                "countryCode": "CA",
                "city": "Toronto",
                "regionName": "Ontario",
            }
        )

        def fake_urlopen(req: urllib.request.Request, timeout: float = 6.0) -> _FakeHTTPResponse:
            if "ipinfo.io" in req.full_url:
                raise urllib.error.URLError("timeout")
            return _FakeHTTPResponse(ip_api_payload)

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            det = detect_isp(timeout=2.0)
        self.assertEqual(det.source, "ip-api.com")
        self.assertEqual(det.ip, "99.88.77.66")
        self.assertEqual(det.provider_name, "Rogers Communications")
        self.assertEqual(det.suggested_email, "support@rci.rogers.com")
        self.assertEqual(det.country, "CA")

    def test_detect_isp_all_fail_and_safe_variant(self) -> None:
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            with self.assertRaises(ISPDetectionError):
                detect_isp(timeout=1.0)
            self.assertIsNone(detect_isp_safe(timeout=1.0))


class TestStorage(unittest.TestCase):
    def test_history_append_load_filter_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            now = datetime.now(timezone.utc)
            old_ts = (now - timedelta(days=20)).strftime("%Y-%m-%dT%H:%M:%SZ")
            recent_ts = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
            skipped_ts = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

            r_old = SpeedTestResult(old_ts, 40.0, 10.0, 22.0, "Cloudflare (ORD)", "wired", engine="cloudflare")
            r_recent = SpeedTestResult(recent_ts, 62.5, 18.2, 14.3, "Cloudflare (ORD)", "wifi", engine="cloudflare")
            r_skipped = SpeedTestResult(
                skipped_ts,
                0.0,
                0.0,
                0.0,
                "",
                "wired",
                skipped=True,
                skip_reason="network_busy",
                busy_mbps=12.4,
                engine="skipped",
            )

            path = append_result(r_old, data_dir)
            append_result(r_recent, data_dir)
            append_result(r_skipped, data_dir)
            self.assertEqual(path, get_history_path(data_dir))

            with path.open("r", encoding="utf-8", newline="") as f:
                header = next(csv.reader(f))
            self.assertEqual(header, CSV_FIELDS)

            all_rows = load_results(data_dir)
            self.assertEqual(len(all_rows), 3)

            recent_only = load_results(data_dir, days=14, include_skipped=True)
            self.assertEqual(len(recent_only), 2)

            completed_recent = load_results(data_dir, days=14, include_skipped=False)
            self.assertEqual(len(completed_recent), 1)
            self.assertEqual(completed_recent[0].download_mbps, 62.5)

            export_path = export_spreadsheet(all_rows, data_dir=data_dir)
            self.assertTrue(export_path.is_file())
            raw_bytes = export_path.read_bytes()
            # UTF-8 BOM present for Excel/Numbers compatibility
            self.assertTrue(raw_bytes.startswith(b"\xef\xbb\xbf"))
            text = raw_bytes.decode("utf-8-sig")
            rows = list(csv.reader(io.StringIO(text)))
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[0][0], "Timestamp (UTC)")
            self.assertEqual(rows[2][5], "Wi-Fi")
            self.assertEqual(rows[3][6], "Yes")

    def test_pending_and_sent_complaints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            self.assertIsNone(load_pending_complaint(data_dir))
            self.assertEqual(load_sent_complaints(data_dir), [])

            draft = {"subject": "Slow speeds", "to_email": "support@example.com"}
            save_pending_complaint(draft, data_dir)
            self.assertEqual(load_pending_complaint(data_dir), draft)

            clear_pending_complaint(data_dir)
            self.assertIsNone(load_pending_complaint(data_dir))
            # Clearing when absent should not error
            clear_pending_complaint(data_dir)

            record_sent_complaint({"subject": "Slow speeds", "to_email": "support@example.com"}, data_dir)
            sent = load_sent_complaints(data_dir)
            self.assertEqual(len(sent), 1)
            self.assertIn("sent_at", sent[0])


if __name__ == "__main__":
    unittest.main()

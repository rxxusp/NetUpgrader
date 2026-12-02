"""Unit tests for netupgrader.storage and netupgrader.analyzer."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from netupgrader.analyzer import AnalysisSummary, HourlyBucket, analyze_results
from netupgrader.config import Config
from netupgrader.speedtest_runner import SpeedTestResult
from netupgrader.storage import (
    append_result,
    clear_pending_complaint,
    export_spreadsheet,
    load_pending_complaint,
    load_results,
    load_sent_complaints,
    record_sent_complaint,
    save_pending_complaint,
)


def _make_result(
    ts: datetime,
    download: float = 90.0,
    upload: float = 20.0,
    ping: float = 15.0,
    connection_type: str = "wired",
    skipped: bool = False,
    skip_reason: str = "",
    busy_mbps: float = 0.0,
    server_name: str = "Test Server",
    engine: str = "cloudflare",
) -> SpeedTestResult:
    return SpeedTestResult(
        timestamp=ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        download_mbps=0.0 if skipped else download,
        upload_mbps=0.0 if skipped else upload,
        ping_ms=0.0 if skipped else ping,
        server_name=server_name,
        connection_type=connection_type,
        skipped=skipped,
        skip_reason=skip_reason,
        busy_mbps=busy_mbps,
        engine=engine,
    )


class TestStorage(unittest.TestCase):
    def test_append_load_and_filter_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            now = datetime.now(timezone.utc)
            old = _make_result(now - timedelta(days=20), download=55.0)
            recent_ok = _make_result(
                now - timedelta(hours=2), download=88.5, connection_type="wired"
            )
            recent_skipped = _make_result(
                now - timedelta(hours=1),
                skipped=True,
                skip_reason="network_busy",
                busy_mbps=14.2,
                connection_type="wifi",
            )

            for item in (old, recent_ok, recent_skipped):
                append_result(item, data_dir=tmp_path)

            all_results = load_results(data_dir=tmp_path)
            self.assertEqual(len(all_results), 3)

            only_completed = load_results(data_dir=tmp_path, include_skipped=False)
            self.assertEqual(len(only_completed), 2)
            self.assertTrue(all(not r.skipped for r in only_completed))

            recent_only = load_results(data_dir=tmp_path, days=7)
            self.assertEqual(len(recent_only), 2)

    def test_export_spreadsheet_utf8_bom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            now = datetime.now(timezone.utc)
            rows = [
                _make_result(now - timedelta(hours=2), download=72.4, upload=12.1, ping=18.2),
                _make_result(
                    now - timedelta(hours=1),
                    skipped=True,
                    skip_reason="network_busy",
                    busy_mbps=9.5,
                ),
            ]
            dest = tmp_path / "export.csv"
            out_path = export_spreadsheet(rows, dest_path=dest, data_dir=tmp_path)
            self.assertEqual(out_path, dest)
            raw = out_path.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            text = raw.decode("utf-8-sig")
            lines = [line for line in text.splitlines() if line.strip()]
            self.assertEqual(len(lines), 3)
            self.assertIn("72.4", lines[1])

    def test_pending_and_sent_complaints_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            self.assertIsNone(load_pending_complaint(data_dir=tmp_path))
            self.assertEqual(load_sent_complaints(data_dir=tmp_path), [])

            pending = {"subject": "Slow speeds", "to_email": "support@isp.example"}
            save_pending_complaint(pending, data_dir=tmp_path)
            loaded = load_pending_complaint(data_dir=tmp_path)
            self.assertEqual(loaded, pending)

            clear_pending_complaint(data_dir=tmp_path)
            self.assertIsNone(load_pending_complaint(data_dir=tmp_path))

            sent = {
                "sent_at": "2026-05-01T12:00:00Z",
                "to_email": "support@isp.example",
                "subject": "Slow speeds",
            }
            record_sent_complaint(sent, data_dir=tmp_path)
            sent_list = load_sent_complaints(data_dir=tmp_path)
            self.assertEqual(len(sent_list), 1)
            self.assertEqual(sent_list[0]["to_email"], "support@isp.example")

    def test_append_migrates_legacy_ten_column_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            history_path = tmp_path / "history.csv"
            history_path.write_text(
                "timestamp,download_mbps,upload_mbps,ping_ms,server_name,connection_type,skipped,skip_reason,busy_mbps,engine\n"
                "2026-05-01T00:00:00Z,120.5,22.0,15.0,Cloudflare,wired,False,,0.2,cloudflare\n",
                encoding="utf-8",
            )
            new_row = SpeedTestResult(
                timestamp="2026-05-01T01:00:00Z",
                download_mbps=140.0,
                upload_mbps=25.0,
                ping_ms=12.0,
                server_name="Cloudflare",
                connection_type="wired",
                jitter_ms=2.4,
                engine="cloudflare",
            )
            append_result(new_row, data_dir=tmp_path)

            loaded = load_results(data_dir=tmp_path, include_skipped=True)
            self.assertEqual(len(loaded), 2)
            self.assertEqual(loaded[0].download_mbps, 120.5)
            self.assertEqual(loaded[0].jitter_ms, 0.0)
            self.assertEqual(loaded[1].jitter_ms, 2.4)


class TestAnalyzer(unittest.TestCase):
    def test_empty_results(self) -> None:
        cfg = Config(plan_download_mbps=100.0, plan_upload_mbps=20.0)
        summary = analyze_results([], cfg)
        self.assertIsInstance(summary, AnalysisSummary)
        self.assertEqual(summary.total_tests, 0)
        self.assertEqual(summary.skipped_tests, 0)
        self.assertEqual(summary.avg_download_mbps, 0.0)
        self.assertFalse(summary.should_complain)
        self.assertFalse(summary.wifi_warning)
        self.assertIsNone(summary.first_test_at)
        self.assertIsNone(summary.last_test_at)
        self.assertIsNone(summary.wired_avg_download_mbps)
        self.assertIsNone(summary.wifi_avg_download_mbps)
        self.assertTrue(json.dumps(summary.to_dict()))

    def test_unconfigured_plan_never_triggers_complaint(self) -> None:
        cfg = Config(plan_download_mbps=0.0, min_tests=10)
        base = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
        results = [_make_result(base + timedelta(hours=i), download=10.0) for i in range(25)]
        summary = analyze_results(results, cfg)
        self.assertFalse(summary.should_complain)
        self.assertTrue(any("not configured" in r.lower() for r in summary.reasons))

    def test_below_min_tests_does_not_complain(self) -> None:
        cfg = Config(
            plan_download_mbps=100.0,
            plan_upload_mbps=20.0,
            min_tests=200,
            threshold_percent=80.0,
        )
        base = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
        results = [_make_result(base + timedelta(hours=i), download=40.0) for i in range(50)]
        summary = analyze_results(results, cfg)
        self.assertEqual(summary.total_tests, 50)
        self.assertEqual(summary.avg_download_mbps, 40.0)
        self.assertEqual(summary.download_pct_of_plan, 40.0)
        self.assertFalse(summary.should_complain)
        self.assertTrue(any("50/200" in r for r in summary.reasons))

    def test_exact_threshold_does_not_complain(self) -> None:
        cfg = Config(plan_download_mbps=100.0, min_tests=200, threshold_percent=80.0)
        base = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
        results = [_make_result(base + timedelta(hours=i), download=80.0) for i in range(210)]
        summary = analyze_results(results, cfg)
        self.assertEqual(summary.total_tests, 210)
        self.assertEqual(summary.avg_download_mbps, 80.0)
        self.assertFalse(summary.should_complain)

    def test_fairness_criteria_met_triggers_complaint_and_excludes_skipped(self) -> None:
        cfg = Config(
            plan_download_mbps=100.0,
            plan_upload_mbps=20.0,
            min_tests=200,
            threshold_percent=80.0,
            evaluation_days=14,
        )
        base = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
        results: list[SpeedTestResult] = []
        for i in range(210):
            results.append(
                _make_result(
                    base + timedelta(hours=i),
                    download=62.0 if i % 2 == 0 else 64.0,
                    upload=10.0,
                    ping=25.0,
                    connection_type="wired",
                )
            )
        for i in range(15):
            results.append(
                _make_result(
                    base + timedelta(hours=i, minutes=30),
                    skipped=True,
                    skip_reason="network_busy",
                    busy_mbps=12.0,
                    connection_type="wired",
                )
            )

        summary = analyze_results(results, cfg)
        self.assertEqual(summary.total_tests, 210)
        self.assertEqual(summary.skipped_tests, 15)
        self.assertEqual(summary.avg_download_mbps, 63.0)
        self.assertEqual(summary.median_download_mbps, 63.0)
        self.assertEqual(summary.worst_download_mbps, 62.0)
        self.assertEqual(summary.best_download_mbps, 64.0)
        self.assertEqual(summary.download_pct_of_plan, 63.0)
        self.assertEqual(summary.upload_pct_of_plan, 50.0)
        self.assertEqual(summary.actual_span_days, round(209 / 24.0, 2))
        self.assertTrue(summary.should_complain)
        self.assertFalse(summary.wifi_warning)
        self.assertTrue(any("210/200" in r for r in summary.reasons))
        self.assertTrue(any("below 80%" in r for r in summary.reasons))

    def test_window_filtering_and_previous_week_slice(self) -> None:
        cfg = Config(plan_download_mbps=100.0, min_tests=5, evaluation_days=14)
        base = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
        results = []
        for day in range(25):
            speed = 95.0 if day < 10 else 50.0
            results.append(_make_result(base + timedelta(days=day), download=speed))

        summary_14d = analyze_results(results, cfg, window_days=14)
        self.assertEqual(summary_14d.window_days, 14)
        self.assertEqual(summary_14d.total_tests, 15)
        self.assertEqual(summary_14d.avg_download_mbps, 50.0)

        older_slice = results[:7]
        prev_summary = analyze_results(older_slice, cfg, window_days=7)
        self.assertEqual(prev_summary.total_tests, 7)
        self.assertEqual(prev_summary.avg_download_mbps, 95.0)

    def test_wifi_warning_and_connection_breakdown(self) -> None:
        cfg = Config(plan_download_mbps=100.0)
        base = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
        results = [
            _make_result(base + timedelta(hours=0), download=90.0, connection_type="wired"),
            _make_result(base + timedelta(hours=1), download=80.0, connection_type="wired"),
            _make_result(base + timedelta(hours=2), download=50.0, connection_type="wifi"),
            _make_result(base + timedelta(hours=3), download=40.0, connection_type="wifi"),
            _make_result(base + timedelta(hours=4), download=45.0, connection_type="wifi"),
            _make_result(base + timedelta(hours=5), download=45.0, connection_type="wifi"),
            _make_result(base + timedelta(hours=6), download=60.0, connection_type="unknown"),
        ]
        summary = analyze_results(results, cfg)
        self.assertEqual(summary.wired_count, 2)
        self.assertEqual(summary.wifi_count, 4)
        self.assertEqual(summary.unknown_conn_count, 1)
        self.assertEqual(summary.wired_avg_download_mbps, 85.0)
        self.assertEqual(summary.wifi_avg_download_mbps, 45.0)
        self.assertTrue(summary.wifi_warning)

        # Exactly 50% wifi should NOT trigger warning (> 0.5 required)
        summary_half = analyze_results(results[:4], cfg)
        self.assertFalse(summary_half.wifi_warning)

    def test_hourly_buckets_and_slowest_hours(self) -> None:
        cfg = Config(plan_download_mbps=100.0)
        day = datetime(2026, 5, 10, 0, 0, tzinfo=timezone.utc)
        speeds_by_hour = {
            0: 95.0,
            8: 88.0,
            19: 42.0,
            20: 35.0,
            21: 48.0,
            22: 70.0,
        }
        results = [
            _make_result(day.replace(hour=h), download=spd, upload=15.0)
            for h, spd in speeds_by_hour.items()
        ]
        summary = analyze_results(results, cfg)
        self.assertEqual(len(summary.hourly_breakdown), 6)
        self.assertEqual(summary.hourly_breakdown[0].hour, 0)
        self.assertEqual(summary.hourly_breakdown[0].label, "12:00 AM - 1:00 AM")

        self.assertEqual(len(summary.slowest_hours), 3)
        self.assertEqual([b.hour for b in summary.slowest_hours], [20, 19, 21])
        self.assertEqual(summary.slowest_hours[0].label, "8:00 PM - 9:00 PM")
        self.assertEqual(summary.slowest_hours[1].label, "7:00 PM - 8:00 PM")
        self.assertIsInstance(summary.slowest_hours[0], HourlyBucket)
        self.assertEqual(summary.slowest_hours[0].to_dict()["avg_download_mbps"], 35.0)

    def test_percentile_consistency_jitter_and_peak_congestion(self) -> None:
        cfg = Config(plan_download_mbps=100.0, threshold_percent=80.0, min_tests=5)
        day = datetime(2026, 5, 10, 0, 0, tzinfo=timezone.utc)
        results = [
            SpeedTestResult((day.replace(hour=9)).strftime("%Y-%m-%dT%H:%M:%SZ"), 95.0, 20.0, 12.0, "S", "wired", jitter_ms=2.0),
            SpeedTestResult((day.replace(hour=10)).strftime("%Y-%m-%dT%H:%M:%SZ"), 90.0, 20.0, 12.0, "S", "wired", jitter_ms=4.0),
            SpeedTestResult((day.replace(hour=14)).strftime("%Y-%m-%dT%H:%M:%SZ"), 85.0, 20.0, 14.0, "S", "wired", jitter_ms=3.0),
            SpeedTestResult((day.replace(hour=20)).strftime("%Y-%m-%dT%H:%M:%SZ"), 30.0, 10.0, 25.0, "S", "wired", jitter_ms=6.0),
            SpeedTestResult((day + timedelta(days=1)).replace(hour=20).strftime("%Y-%m-%dT%H:%M:%SZ"), 40.0, 10.0, 25.0, "S", "wired", jitter_ms=5.0),
            SpeedTestResult((day.replace(hour=21)).strftime("%Y-%m-%dT%H:%M:%SZ"), 0.0, 0.0, 0.0, "", "vpn", skipped=True, skip_reason="vpn_active"),
            SpeedTestResult((day.replace(hour=22)).strftime("%Y-%m-%dT%H:%M:%SZ"), 0.0, 0.0, 0.0, "", "wired", skipped=True, skip_reason="test_failed", error="timeout"),
        ]
        summary = analyze_results(results, cfg)
        self.assertEqual(summary.total_tests, 5)
        self.assertEqual(summary.skipped_tests, 1)
        self.assertEqual(summary.vpn_skipped_tests, 1)
        self.assertEqual(summary.failed_tests, 1)
        self.assertEqual(summary.consistency_pct, 60.0)
        self.assertEqual(summary.avg_jitter_ms, 4.0)
        self.assertAlmostEqual(summary.p10_download_mbps, 34.0, places=1)
        self.assertTrue(summary.peak_congestion_warning)
        self.assertTrue(any("Peak-hour congestion" in r for r in summary.reasons))
        self.assertTrue(any("failed" in r.lower() for r in summary.reasons))


if __name__ == "__main__":
    unittest.main()

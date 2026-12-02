"""Unit tests for netupgrader.scheduler and netupgrader.cli."""

from __future__ import annotations

import contextlib
import io
import os
import plistlib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from netupgrader import cli, scheduler
from netupgrader.config import Config, EmailConfig, load_config, save_config
from netupgrader.isp import ISPDetection
from netupgrader.speedtest_runner import SpeedTestResult
from netupgrader.storage import append_result, load_pending_complaint, load_results


def _make_result(
    download: float = 120.0,
    upload: float = 15.0,
    ping: float = 18.0,
    conn: str = "wired",
    skipped: bool = False,
    skip_reason: str = "",
    busy_mbps: float = 0.0,
    hours_ago: int = 0,
) -> SpeedTestResult:
    ts = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return SpeedTestResult(
        timestamp=ts,
        download_mbps=download,
        upload_mbps=upload,
        ping_ms=ping,
        server_name="Cloudflare Edge",
        connection_type=conn,
        skipped=skipped,
        skip_reason=skip_reason,
        busy_mbps=busy_mbps,
        engine="cloudflare",
    )


class SchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self._env_patcher = mock.patch.dict(os.environ, {"NETUPGRADER_HOME": str(self.tmp_path)})
        self._env_patcher.start()

    def tearDown(self) -> None:
        self._env_patcher.stop()
        self._tmp.cleanup()

    def test_get_platform_variants(self) -> None:
        with mock.patch("netupgrader.scheduler.sys.platform", "darwin"):
            self.assertEqual(scheduler.get_platform(), "macos")
        with mock.patch("netupgrader.scheduler.sys.platform", "win32"):
            self.assertEqual(scheduler.get_platform(), "windows")
        with mock.patch("netupgrader.scheduler.sys.platform", "linux"):
            self.assertEqual(scheduler.get_platform(), "linux")

    def test_build_launchd_plist_xml(self) -> None:
        xml_str = scheduler.build_launchd_plist(
            "/usr/bin/python3",
            ["-m", "netupgrader", "test"],
            label="com.netupgrader.speedtest",
            interval_seconds=3600,
        )
        parsed = plistlib.loads(xml_str.encode("utf-8"))
        self.assertEqual(parsed["Label"], "com.netupgrader.speedtest")
        self.assertEqual(parsed["ProgramArguments"], ["/usr/bin/python3", "-m", "netupgrader", "test"])
        self.assertEqual(parsed["StartInterval"], 3600)

        weekly_xml = scheduler.build_launchd_plist(
            "/usr/bin/python3",
            ["-m", "netupgrader", "report", "--email"],
            label="com.netupgrader.weeklyreport",
            calendar_interval={"Weekday": 0, "Hour": 9, "Minute": 0},
        )
        weekly_parsed = plistlib.loads(weekly_xml.encode("utf-8"))
        self.assertEqual(weekly_parsed["StartCalendarInterval"]["Hour"], 9)

    def test_build_cron_entries_and_merge_idempotency(self) -> None:
        block = scheduler.build_cron_entries("/usr/bin/python3")
        self.assertIn(scheduler.CRON_BEGIN_MARKER, block)
        self.assertIn(scheduler.CRON_END_MARKER, block)
        self.assertIn("-m netupgrader test", block)
        self.assertIn("-m netupgrader report --email", block)

        existing = "30 2 * * * /usr/local/bin/backup.sh\n"
        merged_once = scheduler._merge_cron_block(existing, block)
        merged_twice = scheduler._merge_cron_block(merged_once, block)
        self.assertEqual(merged_once, merged_twice)
        self.assertIn("/usr/local/bin/backup.sh", merged_twice)

        removed = scheduler._merge_cron_block(merged_twice, None)
        self.assertNotIn(scheduler.CRON_BEGIN_MARKER, removed)
        self.assertIn("/usr/local/bin/backup.sh", removed)

    def test_build_windows_task_commands(self) -> None:
        cmds = scheduler.build_windows_task_commands(r"C:\Python312\python.exe")
        self.assertEqual(len(cmds), 2)
        self.assertEqual(cmds[0][0], "schtasks")
        self.assertIn("HOURLY", cmds[0])
        self.assertIn("WEEKLY", cmds[1])

    def test_macos_install_status_uninstall_mocked(self) -> None:
        fake_agents = self.tmp_path / "LaunchAgents"
        completed = mock.Mock(returncode=0, stdout="", stderr="")
        with (
            mock.patch("netupgrader.scheduler.get_platform", return_value="macos"),
            mock.patch("netupgrader.scheduler._get_launch_agents_dir", return_value=fake_agents),
            mock.patch("netupgrader.scheduler.subprocess.run", return_value=completed),
        ):
            dry = scheduler.install_schedule(dry_run=True)
            self.assertEqual(dry["platform"], "macos")
            self.assertFalse(dry["installed"])
            self.assertFalse(fake_agents.exists())

            inst = scheduler.install_schedule(dry_run=False)
            self.assertTrue(inst["installed"])
            self.assertTrue((fake_agents / f"{scheduler.MACOS_HOURLY_LABEL}.plist").is_file())
            self.assertTrue((fake_agents / f"{scheduler.MACOS_WEEKLY_LABEL}.plist").is_file())

            status = scheduler.get_schedule_status()
            self.assertTrue(status["installed"])

            uninst = scheduler.uninstall_schedule(dry_run=False)
            self.assertFalse(uninst["installed"])
            self.assertFalse((fake_agents / f"{scheduler.MACOS_HOURLY_LABEL}.plist").exists())

    def test_linux_install_and_uninstall_mocked(self) -> None:
        crontab_state = {"content": "0 4 * * * /bin/true\n"}

        def fake_run(cmd, input=None, **kwargs):  # noqa: A002
            if cmd == ["crontab", "-l"]:
                return mock.Mock(returncode=0, stdout=crontab_state["content"], stderr="")
            if cmd == ["crontab", "-"]:
                crontab_state["content"] = input or ""
                return mock.Mock(returncode=0, stdout="", stderr="")
            raise AssertionError(f"Unexpected command: {cmd}")

        with (
            mock.patch("netupgrader.scheduler.get_platform", return_value="linux"),
            mock.patch("netupgrader.scheduler.subprocess.run", side_effect=fake_run),
        ):
            inst = scheduler.install_schedule(python_executable="/usr/bin/python3")
            self.assertTrue(inst["installed"])
            self.assertTrue(scheduler.get_schedule_status()["installed"])
            self.assertIn("/bin/true", crontab_state["content"])

            uninst = scheduler.uninstall_schedule()
            self.assertFalse(uninst["installed"])
            self.assertFalse(scheduler.get_schedule_status()["installed"])
            self.assertIn("/bin/true", crontab_state["content"])

    def test_windows_dry_run_and_install_mocked(self) -> None:
        ok = mock.Mock(returncode=0, stdout="SUCCESS", stderr="")
        with (
            mock.patch("netupgrader.scheduler.get_platform", return_value="windows"),
            mock.patch("netupgrader.scheduler.subprocess.run", return_value=ok) as run_mock,
        ):
            dry = scheduler.install_schedule(dry_run=True)
            self.assertEqual(dry["platform"], "windows")
            self.assertEqual(run_mock.call_count, 0)

            inst = scheduler.install_schedule(dry_run=False)
            self.assertTrue(inst["installed"])
            self.assertEqual(run_mock.call_count, 2)


class CLITests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self._env_patcher = mock.patch.dict(os.environ, {"NETUPGRADER_HOME": str(self.tmp_path)})
        self._env_patcher.start()

    def tearDown(self) -> None:
        self._env_patcher.stop()
        self._tmp.cleanup()

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_default_command_and_ui_subcommand(self) -> None:
        with mock.patch("netupgrader.cli.run_ui") as run_ui_mock:
            code = cli.main([])
            self.assertEqual(code, 0)
            run_ui_mock.assert_called_once_with(data_dir=None)

        with mock.patch("netupgrader.cli.run_ui") as run_ui_mock:
            code = cli.main(["ui", "--host", "127.0.0.1", "--port", "9012", "--no-browser"])
            self.assertEqual(code, 0)
            run_ui_mock.assert_called_once_with(
                host="127.0.0.1",
                port=9012,
                open_browser=False,
                data_dir=None,
            )

    def test_setup_wizard_interactive(self) -> None:
        detected = ISPDetection(
            ip="73.1.2.3",
            raw_org="AS7922 Comcast Cable Communications, LLC",
            provider_name="Comcast / Xfinity",
            suggested_email="we_can_help@cable.comcast.com",
            country="US",
            city="Chicago",
            region="IL",
        )
        answers = iter([
            "",              # provider name (accept detected)
            "",              # provider email (accept suggested)
            "300",           # plan download
            "20",            # plan upload
            "Alex Smith",    # customer name
            "ACC-1234",      # account number
            "y",             # confirm before send
            "y",             # configure email
            "gmail",         # preset
            "alex@gmail.com",  # username
            "app-pass-xyz",  # password (non-tty uses input)
            "",              # from address (accept username)
            "y",             # weekly report email
            "n",             # enable scheduler now
        ])

        with (
            mock.patch("netupgrader.cli.detect_isp_safe", return_value=detected),
            mock.patch("builtins.input", side_effect=lambda _prompt="": next(answers)),
            mock.patch("netupgrader.cli.sys.stdin.isatty", return_value=False),
        ):
            code, stdout, _ = self._run_cli(["setup"])

        self.assertEqual(code, 0)
        self.assertIn("Configuration saved", stdout)
        cfg = load_config(self.tmp_path)
        self.assertTrue(cfg.setup_complete)
        self.assertEqual(cfg.provider_name, "Comcast / Xfinity")
        self.assertEqual(cfg.provider_email, "we_can_help@cable.comcast.com")
        self.assertEqual(cfg.plan_download_mbps, 300.0)
        self.assertEqual(cfg.plan_upload_mbps, 20.0)
        self.assertTrue(cfg.confirm_before_send)
        self.assertTrue(cfg.email.enabled)
        self.assertEqual(cfg.email.smtp_host, "smtp.gmail.com")
        self.assertEqual(cfg.email.password, "app-pass-xyz")

    def test_setup_wizard_updates_suggested_email_when_isp_corrected(self) -> None:
        detected = ISPDetection(
            ip="73.1.2.3",
            raw_org="AS7922 Comcast Cable Communications, LLC",
            provider_name="Comcast / Xfinity",
            suggested_email="we_can_help@cable.comcast.com",
            country="US",
        )
        answers = iter([
            "Spectrum",      # correct ISP from Comcast to Spectrum
            "",              # accept updated Spectrum support email
            "200",           # plan download
            "10",            # plan upload
            "",              # customer name
            "",              # account number
            "y",             # confirm before send
            "n",             # skip email setup
            "n",             # skip scheduler
        ])
        with (
            mock.patch("netupgrader.cli.detect_isp_safe", return_value=detected),
            mock.patch("builtins.input", side_effect=lambda _prompt="": next(answers)),
        ):
            code, _, _ = self._run_cli(["setup"])

        self.assertEqual(code, 0)
        cfg = load_config(self.tmp_path)
        self.assertEqual(cfg.provider_name, "Spectrum")
        self.assertNotEqual(cfg.provider_email, "we_can_help@cable.comcast.com")
        self.assertTrue(bool(cfg.provider_email))

    def test_test_subcommand_normal_force_and_busy_skip(self) -> None:
        save_config(
            Config(provider_name="Spectrum", plan_download_mbps=200.0, plan_upload_mbps=10.0),
            data_dir=self.tmp_path,
        )

        skipped_res = _make_result(download=0.0, upload=0.0, skipped=True, skip_reason="network_busy", busy_mbps=14.2)
        with mock.patch("netupgrader.cli.run_speedtest", return_value=skipped_res) as st_mock:
            code, stdout, _ = self._run_cli(["test"])
            self.assertEqual(code, 0)
            self.assertIn("skipped", stdout.lower())
            self.assertTrue(st_mock.call_args.kwargs["check_busy"])

        good_res = _make_result(download=185.0, upload=11.0, ping=12.0, conn="wired")
        with mock.patch("netupgrader.cli.run_speedtest", return_value=good_res) as st_mock:
            code, stdout, _ = self._run_cli(["test", "--force"])
            self.assertEqual(code, 0)
            self.assertIn("185.00 Mbps", stdout)
            self.assertFalse(st_mock.call_args.kwargs["check_busy"])

        self.assertEqual(len(load_results(self.tmp_path, include_skipped=True)), 2)

    def test_test_queues_pending_complaint_when_criteria_met(self) -> None:
        cfg = Config(
            provider_name="Comcast / Xfinity",
            provider_email="support@example.com",
            plan_download_mbps=100.0,
            plan_upload_mbps=10.0,
            min_tests=3,
            threshold_percent=80.0,
            confirm_before_send=True,
        )
        save_config(cfg, data_dir=self.tmp_path)
        append_result(_make_result(download=50.0, hours_ago=4), data_dir=self.tmp_path)
        append_result(_make_result(download=55.0, hours_ago=2), data_dir=self.tmp_path)

        slow_res = _make_result(download=52.0, hours_ago=0)
        with (
            mock.patch("netupgrader.cli.run_speedtest", return_value=slow_res),
            mock.patch("netupgrader.cli.send_complaint") as send_mock,
        ):
            code, stdout, _ = self._run_cli(["test", "--force"])

        self.assertEqual(code, 0)
        self.assertIn("Nothing was sent automatically", stdout)
        send_mock.assert_not_called()
        pending = load_pending_complaint(data_dir=self.tmp_path)
        self.assertIsNotNone(pending)
        self.assertEqual(pending["to_email"], "support@example.com")

    def test_status_report_and_export_subcommands(self) -> None:
        cfg = Config(
            provider_name="Google Fiber",
            provider_email="support@fiber.example.com",
            plan_download_mbps=500.0,
            plan_upload_mbps=500.0,
            email=EmailConfig(
                enabled=True,
                smtp_host="smtp.gmail.com",
                smtp_port=587,
                username="user@gmail.com",
                password="secret",
                from_address="user@gmail.com",
            ),
        )
        save_config(cfg, data_dir=self.tmp_path)
        append_result(_make_result(download=470.0, upload=460.0, conn="wired"), data_dir=self.tmp_path)

        with mock.patch(
            "netupgrader.cli.get_schedule_status",
            return_value={"platform": "macos", "installed": False, "details": "Not installed"},
        ):
            code, stdout, _ = self._run_cli(["status"])
            self.assertEqual(code, 0)
            self.assertIn("Google Fiber", stdout)
            self.assertIn("470.00 Mbps", stdout)

        with mock.patch("netupgrader.cli.send_email") as email_mock:
            code, stdout, _ = self._run_cli(["report", "--days", "7", "--email"])
            self.assertEqual(code, 0)
            self.assertIn("Weekly report emailed", stdout)
            email_mock.assert_called_once()

        out_csv = self.tmp_path / "custom_export.csv"
        code, stdout, _ = self._run_cli(["export", "--output", str(out_csv)])
        self.assertEqual(code, 0)
        self.assertTrue(out_csv.is_file())
        self.assertIn("Exported 1 test records", stdout)

    def test_complain_dry_run_cancel_and_confirm(self) -> None:
        cfg = Config(
            provider_name="Spectrum",
            provider_email="support@spectrum.example.com",
            plan_download_mbps=100.0,
            plan_upload_mbps=10.0,
            min_tests=2,
            confirm_before_send=True,
            email=EmailConfig(
                enabled=True,
                smtp_host="smtp.gmail.com",
                smtp_port=587,
                username="user@gmail.com",
                password="secret",
                from_address="user@gmail.com",
            ),
        )
        save_config(cfg, data_dir=self.tmp_path)
        append_result(_make_result(download=45.0, hours_ago=2), data_dir=self.tmp_path)
        append_result(_make_result(download=48.0, hours_ago=1), data_dir=self.tmp_path)

        # Dry run never sends
        with mock.patch("netupgrader.cli.send_complaint") as send_mock:
            code, stdout, _ = self._run_cli(["complain", "--dry-run"])
            self.assertEqual(code, 0)
            self.assertIn("Dry run", stdout)
            send_mock.assert_not_called()

        # Interactive "n" cancels sending
        with (
            mock.patch("builtins.input", return_value="n"),
            mock.patch("netupgrader.cli.send_complaint") as send_mock,
        ):
            code, stdout, _ = self._run_cli(["complain"])
            self.assertEqual(code, 0)
            self.assertIn("Cancelled", stdout)
            send_mock.assert_not_called()

        # --yes sends with confirmed=True
        with mock.patch("netupgrader.cli.send_complaint", return_value={"to_email": cfg.provider_email}) as send_mock:
            code, stdout, _ = self._run_cli(["complain", "--yes"])
            self.assertEqual(code, 0)
            self.assertIn("Complaint email sent", stdout)
            send_mock.assert_called_once()
            self.assertTrue(send_mock.call_args.kwargs["confirmed"])

    def test_schedule_subcommands(self) -> None:
        with (
            mock.patch(
                "netupgrader.cli.get_schedule_status",
                return_value={"platform": "linux", "installed": False, "details": "Not installed"},
            ),
            mock.patch(
                "netupgrader.cli.install_schedule",
                return_value={"platform": "linux", "installed": False, "details": "Dry run"},
            ) as inst_mock,
            mock.patch(
                "netupgrader.cli.uninstall_schedule",
                return_value={"platform": "linux", "installed": False, "details": "Dry run"},
            ) as uninst_mock,
        ):
            code1, out1, _ = self._run_cli(["schedule", "status"])
            self.assertEqual(code1, 0)
            self.assertIn("Not installed", out1)

            code2, _, _ = self._run_cli(["schedule", "install", "--dry-run"])
            self.assertEqual(code2, 0)
            inst_mock.assert_called_once_with(dry_run=True)

            code3, _, _ = self._run_cli(["schedule", "uninstall", "--dry-run"])
            self.assertEqual(code3, 0)
            uninst_mock.assert_called_once_with(dry_run=True)

            code4, _, _ = self._run_cli(["--data-dir", str(self.tmp_path), "schedule", "install", "--dry-run"])
            self.assertEqual(code4, 0)
            inst_mock.assert_called_with(dry_run=True, data_dir=self.tmp_path)

    def test_scheduled_report_skips_email_quietly_and_saves_local_report(self) -> None:
        cfg = Config(
            provider_name="Comcast / Xfinity",
            plan_download_mbps=100.0,
            weekly_report_email=False,
            email=EmailConfig(enabled=False),
        )
        save_config(cfg, data_dir=self.tmp_path)
        append_result(_make_result(download=92.0, hours_ago=1), data_dir=self.tmp_path)

        with mock.patch("netupgrader.cli.send_email") as email_mock:
            code, stdout, stderr = self._run_cli(["report", "--email", "--scheduled"])
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("skipped per settings", stdout.lower())
        email_mock.assert_not_called()
        self.assertTrue((self.tmp_path / "reports" / "latest_weekly_report.txt").is_file())
        self.assertTrue((self.tmp_path / "reports" / "latest_weekly_report.html").is_file())

    def test_doctor_and_json_cli_flags(self) -> None:
        import json

        cfg = Config(provider_name="Google Fiber", plan_download_mbps=500.0, plan_upload_mbps=500.0)
        save_config(cfg, data_dir=self.tmp_path)
        append_result(_make_result(download=480.0, upload=475.0), data_dir=self.tmp_path)

        with (
            mock.patch("netupgrader.cli.detect_connection_type", return_value="wired"),
            mock.patch(
                "netupgrader.cli.get_schedule_status",
                return_value={"platform": "linux", "installed": True, "details": "Installed"},
            ),
        ):
            code_doc, out_doc, _ = self._run_cli(["doctor"])
            self.assertEqual(code_doc, 0)
            self.assertIn("NetUpgrader Doctor", out_doc)

            code_doc_json, out_doc_json, _ = self._run_cli(["doctor", "--json"])
            self.assertEqual(code_doc_json, 0)
            doc_data = json.loads(out_doc_json)
            self.assertEqual(doc_data["version"], "0.2.0")
            self.assertTrue(len(doc_data["checks"]) >= 6)

            code_st, out_st, _ = self._run_cli(["status", "--json"])
            self.assertEqual(code_st, 0)
            st_data = json.loads(out_st)
            self.assertEqual(st_data["summary"]["total_tests"], 1)

            code_rep, out_rep, _ = self._run_cli(["report", "--json"])
            self.assertEqual(code_rep, 0)
            rep_data = json.loads(out_rep)
            self.assertIn("text", rep_data)

    def test_test_failure_logs_failed_row_and_returns_nonzero(self) -> None:
        save_config(Config(plan_download_mbps=100.0), data_dir=self.tmp_path)
        with (
            mock.patch("netupgrader.cli.run_speedtest", side_effect=RuntimeError("DNS failure")),
            mock.patch("netupgrader.cli.detect_connection_type", return_value="wired"),
        ):
            code, _, stderr = self._run_cli(["test", "--force"])
        self.assertEqual(code, 1)
        self.assertIn("DNS failure", stderr)
        rows = load_results(self.tmp_path, include_skipped=True)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].skipped)
        self.assertEqual(rows[0].skip_reason, "test_failed")
        self.assertEqual(rows[0].error, "DNS failure")


if __name__ == "__main__":
    unittest.main()

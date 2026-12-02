"""Unit tests for netupgrader.reporter, netupgrader.mailer, and netupgrader.scheduler."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import plistlib
import smtplib
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from netupgrader.analyzer import AnalysisSummary, analyze_results
from netupgrader.config import Config, EmailConfig
from netupgrader.mailer import SMTP_PRESETS, MailerError, send_complaint, send_email
from netupgrader.reporter import (
    ComplaintDraft,
    build_complaint_draft,
    format_weekly_report_html,
    format_weekly_report_text,
    get_next_steps,
)
from netupgrader.scheduler import (
    CRON_BEGIN_MARKER,
    CRON_END_MARKER,
    MACOS_HOURLY_LABEL,
    MACOS_WEEKLY_LABEL,
    WINDOWS_HOURLY_TASK,
    WINDOWS_WEEKLY_TASK,
    _merge_cron_block,
    build_cron_entries,
    build_launchd_plist,
    build_windows_task_commands,
    get_platform,
    get_schedule_status,
    install_schedule,
    uninstall_schedule,
)
from netupgrader.speedtest_runner import SpeedTestResult
from netupgrader.storage import (
    load_pending_complaint,
    load_sent_complaints,
    save_pending_complaint,
)


def _sample_summary(
    avg_speed: float = 58.0,
    count: int = 210,
    wifi: bool = False,
) -> tuple[Config, AnalysisSummary]:
    cfg = Config(
        provider_name="Comcast / Xfinity",
        provider_email="support@xfinity.example",
        plan_download_mbps=100.0,
        plan_upload_mbps=20.0,
        min_tests=200,
        threshold_percent=80.0,
        customer_name="Alex Rivera",
        account_number="ACCT-998877",
        country="US",
        confirm_before_send=True,
        email=EmailConfig(
            enabled=True,
            smtp_host="smtp.gmail.com",
            smtp_port=587,
            use_tls=True,
            use_ssl=False,
            username="alex@example.com",
            password="app-password-123",
            from_address="alex@example.com",
        ),
    )
    base = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
    results = [
        SpeedTestResult(
            timestamp=(base + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            download_mbps=avg_speed - 8.0 if (i % 24 == 20) else avg_speed,
            upload_mbps=11.0,
            ping_ms=22.0,
            server_name="Chicago #1",
            connection_type="wifi" if wifi else ("wired" if i % 4 != 0 else "wifi"),
            skipped=False,
            engine="cloudflare",
        )
        for i in range(count)
    ]
    results.append(
        SpeedTestResult(
            timestamp=(base + timedelta(hours=1, minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            download_mbps=0.0,
            upload_mbps=0.0,
            ping_ms=0.0,
            server_name="",
            connection_type="wired",
            skipped=True,
            skip_reason="network_busy",
            busy_mbps=16.4,
            engine="",
        )
    )
    return cfg, analyze_results(results, cfg)


class TestReporter(unittest.TestCase):
    def test_complaint_draft_roundtrip(self) -> None:
        draft = ComplaintDraft(
            subject="Speed inquiry",
            body="Detailed report body",
            to_email="isp@example.com",
            attachment_path="/tmp/log.csv",
            created_at="2026-05-15T10:00:00Z",
            summary={"total_tests": 210},
        )
        restored = ComplaintDraft.from_dict(draft.to_dict())
        self.assertEqual(restored, draft)

    def test_get_next_steps_by_country_never_auto_escalates(self) -> None:
        us_steps = get_next_steps("US", "Comcast / Xfinity")
        self.assertTrue(any("consumercomplaints.fcc.gov" in s for s in us_steps))
        self.assertTrue(any("never escalates automatically" in s.lower() for s in us_steps))

        ca_steps = get_next_steps("CA", "")
        self.assertTrue(any("ccts" in s.lower() or "crtc" in s.lower() for s in ca_steps))

        uk_steps = get_next_steps("UK", "")
        self.assertTrue(any("ofcom" in s.lower() for s in uk_steps))

        other_steps = get_next_steps("ZZ", "")
        self.assertTrue(any("regulator" in s.lower() for s in other_steps))

        de_steps = get_next_steps("DE", "")
        self.assertTrue(any("bundesnetzagentur" in s.lower() for s in de_steps))
        fr_steps = get_next_steps("FR", "")
        self.assertTrue(any("arcep" in s.lower() for s in fr_steps))
        nl_steps = get_next_steps("NL", "")
        self.assertTrue(any("consuwijzer" in s.lower() for s in nl_steps))
        au_steps = get_next_steps("AU", "")
        self.assertTrue(any("tio.com.au" in s.lower() for s in au_steps))

    def test_build_complaint_draft_contains_key_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg, summary = _sample_summary(avg_speed=58.0, count=210)
            csv_path = tmp_path / "netupgrader_log.csv"
            csv_path.write_text("timestamp,download_mbps\n", encoding="utf-8")

            draft = build_complaint_draft(summary, cfg, csv_path)
            self.assertEqual(draft.to_email, "support@xfinity.example")
            self.assertIn("Comcast / Xfinity", draft.subject)
            self.assertIn("100 Mbps", draft.body)
            self.assertIn("210", draft.body)
            self.assertIn("1 tests were automatically skipped", draft.body)
            self.assertIn("Wired Ethernet", draft.body)
            self.assertIn("8:00 PM - 9:00 PM", draft.body)
            self.assertIn("netupgrader_log.csv", draft.body)
            self.assertIn("Alex Rivera", draft.body)
            self.assertIn("ACCT-998877", draft.body)
            self.assertIn("10th-Percentile", draft.body)
            self.assertIn("Plan Consistency", draft.body)
            self.assertEqual(draft.summary["total_tests"], 210)

    def test_weekly_report_text_healthy_and_underperforming(self) -> None:
        cfg_slow, summary_slow = _sample_summary(avg_speed=58.0, count=210, wifi=True)
        _, prev_summary = _sample_summary(avg_speed=68.0, count=100)

        text_slow = format_weekly_report_text(
            summary_slow, cfg_slow, previous_summary=prev_summary
        )
        self.assertIn("COMPLAINT READY", text_slow)
        self.assertIn("Trend vs previous period", text_slow)
        self.assertIn("Wi-Fi", text_slow)
        self.assertIn("Suggested Next Steps", text_slow)
        self.assertIn("[", text_slow)
        self.assertIn("]", text_slow)

        cfg_ok, summary_ok = _sample_summary(avg_speed=94.0, count=50, wifi=False)
        text_ok = format_weekly_report_text(summary_ok, cfg_ok)
        self.assertIn("HEALTHY", text_ok)
        self.assertIn("Everything looks healthy", text_ok)

        empty_summary = analyze_results([], cfg_ok)
        text_empty = format_weekly_report_text(empty_summary, cfg_ok)
        self.assertIn("NO DATA YET", text_empty)

    def test_weekly_report_html_escapes_and_formats(self) -> None:
        cfg, summary = _sample_summary(avg_speed=55.0, count=210, wifi=True)
        cfg.provider_name = 'Bad <script>alert("x")</script> ISP'
        html_out = format_weekly_report_html(summary, cfg)
        self.assertIn("<!DOCTYPE html>", html_out)
        self.assertNotIn("<script>", html_out)
        self.assertIn("&lt;script&gt;", html_out)
        self.assertIn("Wi-Fi Caveat", html_out)
        self.assertIn("Slowest Hours", html_out)


class TestMailer(unittest.TestCase):
    def test_smtp_presets_complete(self) -> None:
        for key in ("gmail", "outlook", "yahoo", "icloud", "fastmail"):
            self.assertIn(key, SMTP_PRESETS)
            preset = SMTP_PRESETS[key]
            self.assertTrue(preset["smtp_host"])
            self.assertIsInstance(preset["smtp_port"], int)
            self.assertIn("use_tls", preset)
            self.assertIn("use_ssl", preset)
            self.assertIn("app", preset["help_note"].lower())

    def test_send_email_starttls_with_html_and_csv_attachment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_file = Path(tmp) / "speeds.csv"
            csv_file.write_text("Timestamp,Download\n2026-05-01T00:00:00Z,55.2\n", encoding="utf-8")

            email_cfg = EmailConfig(
                enabled=True,
                smtp_host="smtp.gmail.com",
                smtp_port=587,
                use_tls=True,
                use_ssl=False,
                username="user@gmail.com",
                password="secret-app-password",
                from_address="user@gmail.com",
            )

            mock_smtp_instance = MagicMock()
            mock_smtp_cm = MagicMock()
            mock_smtp_cm.__enter__.return_value = mock_smtp_instance

            with patch("netupgrader.mailer.smtplib.SMTP", return_value=mock_smtp_cm) as smtp_cls:
                send_email(
                    email_cfg=email_cfg,
                    to_address="support@isp.example",
                    subject="Weekly Speed Report",
                    body_text="Plain text body",
                    body_html="<p>HTML body</p>",
                    attachment_path=csv_file,
                )

            smtp_cls.assert_called_once_with("smtp.gmail.com", 587, timeout=30)
            mock_smtp_instance.starttls.assert_called_once()
            mock_smtp_instance.login.assert_called_once_with(
                "user@gmail.com", "secret-app-password"
            )
            mock_smtp_instance.send_message.assert_called_once()

            sent_msg = mock_smtp_instance.send_message.call_args[0][0]
            self.assertEqual(sent_msg["To"], "support@isp.example")
            self.assertEqual(sent_msg["Subject"], "Weekly Speed Report")
            attachments = list(sent_msg.iter_attachments())
            self.assertEqual(len(attachments), 1)
            self.assertEqual(attachments[0].get_filename(), "speeds.csv")

    def test_send_email_ssl_and_password_precedence(self) -> None:
        email_cfg = EmailConfig(
            enabled=True,
            smtp_host="smtp.fastmail.com",
            smtp_port=465,
            use_tls=False,
            use_ssl=True,
            username="user@fastmail.com",
            password="",
            from_address="user@fastmail.com",
        )

        mock_ssl_instance = MagicMock()
        mock_ssl_cm = MagicMock()
        mock_ssl_cm.__enter__.return_value = mock_ssl_instance

        with patch.dict(os.environ, {"NETUPGRADER_EMAIL_PASSWORD": "env-pass"}, clear=False):
            with patch("netupgrader.mailer.smtplib.SMTP_SSL", return_value=mock_ssl_cm) as ssl_cls:
                send_email(email_cfg, "dest@example.com", "Subj", "Body")
            ssl_cls.assert_called_once()
            mock_ssl_instance.login.assert_called_once_with("user@fastmail.com", "env-pass")

            mock_ssl_instance.reset_mock()
            with patch("netupgrader.mailer.smtplib.SMTP_SSL", return_value=mock_ssl_cm):
                send_email(
                    email_cfg,
                    "dest@example.com",
                    "Subj",
                    "Body",
                    password_override="override-pass",
                )
            mock_ssl_instance.login.assert_called_once_with("user@fastmail.com", "override-pass")

    def test_send_email_validation_and_smtp_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_without_pw = {k: v for k, v in os.environ.items() if k != "NETUPGRADER_EMAIL_PASSWORD"}
            with patch.dict(os.environ, env_without_pw, clear=True):
                with self.assertRaisesRegex(MailerError, "Recipient"):
                    send_email(EmailConfig(smtp_host="smtp.example.com"), "", "S", "B")

                with self.assertRaisesRegex(MailerError, "SMTP host"):
                    send_email(EmailConfig(), "a@b.com", "S", "B")

                with self.assertRaisesRegex(MailerError, "password"):
                    send_email(
                        EmailConfig(smtp_host="smtp.example.com", username="u@example.com"),
                        "a@b.com",
                        "S",
                        "B",
                    )

                with self.assertRaisesRegex(MailerError, "Attachment"):
                    send_email(
                        EmailConfig(
                            smtp_host="smtp.example.com",
                            username="u@example.com",
                            password="pw",
                        ),
                        "a@b.com",
                        "S",
                        "B",
                        attachment_path=Path(tmp) / "missing.csv",
                    )

                with patch(
                    "netupgrader.mailer.smtplib.SMTP",
                    side_effect=smtplib.SMTPAuthenticationError(535, b"Bad auth"),
                ):
                    with self.assertRaisesRegex(MailerError, "Failed to send email"):
                        send_email(
                            EmailConfig(
                                smtp_host="smtp.example.com",
                                username="u@example.com",
                                password="pw",
                            ),
                            "a@b.com",
                            "S",
                            "B",
                        )

    def test_send_complaint_safety_guard_blocks_unconfirmed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg, summary = _sample_summary()
            csv_path = tmp_path / "log.csv"
            csv_path.write_text("a,b\n1,2\n", encoding="utf-8")
            draft = build_complaint_draft(summary, cfg, csv_path)
            save_pending_complaint(draft.to_dict(), data_dir=tmp_path)

            with patch("netupgrader.mailer.smtplib.SMTP") as mock_smtp:
                with self.assertRaisesRegex(
                    PermissionError, "Final confirmation required before sending complaint."
                ):
                    send_complaint(draft, cfg, confirmed=False, data_dir=tmp_path)

            mock_smtp.assert_not_called()
            self.assertIsNotNone(load_pending_complaint(data_dir=tmp_path))
            self.assertEqual(load_sent_complaints(data_dir=tmp_path), [])

    def test_send_complaint_confirmed_sends_records_and_clears_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg, summary = _sample_summary()
            csv_path = tmp_path / "log.csv"
            csv_path.write_text("a,b\n1,2\n", encoding="utf-8")
            draft = build_complaint_draft(summary, cfg, csv_path)
            save_pending_complaint(draft.to_dict(), data_dir=tmp_path)

            mock_smtp_instance = MagicMock()
            mock_smtp_cm = MagicMock()
            mock_smtp_cm.__enter__.return_value = mock_smtp_instance

            with patch("netupgrader.mailer.smtplib.SMTP", return_value=mock_smtp_cm):
                record = send_complaint(draft, cfg, confirmed=True, data_dir=tmp_path)

            self.assertEqual(record["to_email"], "support@xfinity.example")
            self.assertTrue(record["confirmed"])
            self.assertIsNone(load_pending_complaint(data_dir=tmp_path))
            sent = load_sent_complaints(data_dir=tmp_path)
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]["subject"], draft.subject)

    def test_send_complaint_allowed_when_confirm_before_send_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg, summary = _sample_summary()
            cfg.confirm_before_send = False
            csv_path = tmp_path / "log.csv"
            csv_path.write_text("a,b\n1,2\n", encoding="utf-8")
            draft = build_complaint_draft(summary, cfg, csv_path)

            mock_smtp_instance = MagicMock()
            mock_smtp_cm = MagicMock()
            mock_smtp_cm.__enter__.return_value = mock_smtp_instance

            with patch("netupgrader.mailer.smtplib.SMTP", return_value=mock_smtp_cm):
                record = send_complaint(draft, cfg, confirmed=False, data_dir=tmp_path)

            self.assertEqual(record["to_email"], "support@xfinity.example")
            self.assertEqual(len(load_sent_complaints(data_dir=tmp_path)), 1)


class TestScheduler(unittest.TestCase):
    def test_get_platform_detection(self) -> None:
        with patch("netupgrader.scheduler.sys.platform", "darwin"):
            self.assertEqual(get_platform(), "macos")
        with patch("netupgrader.scheduler.sys.platform", "win32"):
            self.assertEqual(get_platform(), "windows")
        with patch("netupgrader.scheduler.sys.platform", "linux"):
            self.assertEqual(get_platform(), "linux")

    def test_build_launchd_plist_valid_xml(self) -> None:
        hourly_xml = build_launchd_plist(
            "/usr/bin/python3",
            ["-m", "netupgrader", "test"],
            MACOS_HOURLY_LABEL,
            interval_seconds=3600,
        )
        parsed = plistlib.loads(hourly_xml.encode("utf-8"))
        self.assertEqual(parsed["Label"], MACOS_HOURLY_LABEL)
        self.assertEqual(
            parsed["ProgramArguments"], ["/usr/bin/python3", "-m", "netupgrader", "test"]
        )
        self.assertEqual(parsed["StartInterval"], 3600)

        weekly_xml = build_launchd_plist(
            "/usr/bin/python3",
            ["-m", "netupgrader", "report", "--email"],
            MACOS_WEEKLY_LABEL,
            calendar_interval={"Weekday": 0, "Hour": 9, "Minute": 0},
        )
        parsed_weekly = plistlib.loads(weekly_xml.encode("utf-8"))
        self.assertEqual(
            parsed_weekly["StartCalendarInterval"], {"Weekday": 0, "Hour": 9, "Minute": 0}
        )

    def test_build_cron_entries_and_idempotent_merge(self) -> None:
        block = build_cron_entries("/usr/bin/python3")
        self.assertIn(CRON_BEGIN_MARKER, block)
        self.assertIn(CRON_END_MARKER, block)
        self.assertIn("0 * * * *", block)
        self.assertIn("-m netupgrader test", block)
        self.assertIn("0 9 * * 0", block)
        self.assertIn("-m netupgrader report --email", block)

        existing = "30 2 * * * /usr/bin/backup.sh\n"
        merged_once = _merge_cron_block(existing, block)
        merged_twice = _merge_cron_block(merged_once, block)
        self.assertEqual(merged_once, merged_twice)
        self.assertEqual(merged_twice.count(CRON_BEGIN_MARKER), 1)
        self.assertIn("/usr/bin/backup.sh", merged_twice)

        removed = _merge_cron_block(merged_twice, None)
        self.assertNotIn(CRON_BEGIN_MARKER, removed)
        self.assertIn("/usr/bin/backup.sh", removed)

    def test_build_windows_task_commands(self) -> None:
        cmds = build_windows_task_commands(r"C:\Python314\python.exe")
        self.assertEqual(len(cmds), 2)
        self.assertEqual(cmds[0][0], "schtasks")
        self.assertIn("/Create", cmds[0])
        self.assertIn(WINDOWS_HOURLY_TASK, cmds[0])
        self.assertIn(WINDOWS_WEEKLY_TASK, cmds[1])
        self.assertIn("SUN", cmds[1])

    def test_macos_install_status_uninstall_mocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_home = tmp_path / "home"
            fake_home.mkdir()

            with (
                patch.dict(os.environ, {"NETUPGRADER_HOME": str(tmp_path / "data")}, clear=False),
                patch("netupgrader.scheduler.sys.platform", "darwin"),
                patch("netupgrader.scheduler.Path.home", return_value=fake_home),
                patch("netupgrader.scheduler.subprocess.run") as mock_run,
            ):
                mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")

                dry = install_schedule("/usr/bin/python3", dry_run=True)
                self.assertEqual(dry["platform"], "macos")
                self.assertFalse(dry["installed"])
                self.assertEqual(len(dry["artifacts"]), 2)
                mock_run.assert_not_called()

                res = install_schedule("/usr/bin/python3", dry_run=False)
                self.assertTrue(res["installed"])
                self.assertTrue(
                    (fake_home / "Library" / "LaunchAgents" / f"{MACOS_HOURLY_LABEL}.plist").is_file()
                )
                self.assertTrue(
                    (fake_home / "Library" / "LaunchAgents" / f"{MACOS_WEEKLY_LABEL}.plist").is_file()
                )

                status = get_schedule_status()
                self.assertEqual(status["platform"], "macos")
                self.assertTrue(status["installed"])

                uninstalled = uninstall_schedule(dry_run=False)
                self.assertFalse(uninstalled["installed"])
                self.assertFalse(get_schedule_status()["installed"])

    def test_linux_install_status_uninstall_mocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            crontab_state = {"content": ""}

            def fake_run(cmd, input=None, **_kwargs):
                if cmd == ["crontab", "-l"]:
                    if crontab_state["content"]:
                        return MagicMock(returncode=0, stdout=crontab_state["content"], stderr="")
                    return MagicMock(returncode=1, stdout="", stderr="no crontab")
                if cmd == ["crontab", "-"]:
                    crontab_state["content"] = input or ""
                    return MagicMock(returncode=0, stdout="", stderr="")
                return MagicMock(returncode=0, stdout="", stderr="")

            with (
                patch.dict(os.environ, {"NETUPGRADER_HOME": str(Path(tmp) / "data")}, clear=False),
                patch("netupgrader.scheduler.sys.platform", "linux"),
                patch("netupgrader.scheduler.subprocess.run", side_effect=fake_run),
            ):
                self.assertFalse(get_schedule_status()["installed"])
                res = install_schedule("/usr/bin/python3", dry_run=False)
                self.assertTrue(res["installed"])
                self.assertTrue(get_schedule_status()["installed"])
                uninstall_schedule(dry_run=False)
                self.assertFalse(get_schedule_status()["installed"])

    def test_windows_install_status_uninstall_mocked(self) -> None:
        installed_tasks: set[str] = set()

        def fake_run(cmd, **_kwargs):
            if "/Create" in cmd:
                tn = cmd[cmd.index("/TN") + 1]
                installed_tasks.add(tn)
                return MagicMock(returncode=0, stdout="SUCCESS", stderr="")
            if "/Query" in cmd:
                tn = cmd[cmd.index("/TN") + 1]
                return MagicMock(
                    returncode=0 if tn in installed_tasks else 1, stdout="", stderr=""
                )
            if "/Delete" in cmd:
                tn = cmd[cmd.index("/TN") + 1]
                installed_tasks.discard(tn)
                return MagicMock(returncode=0, stdout="", stderr="")
            return MagicMock(returncode=0, stdout="", stderr="")

        with (
            patch("netupgrader.scheduler.sys.platform", "win32"),
            patch("netupgrader.scheduler.subprocess.run", side_effect=fake_run),
        ):
            self.assertFalse(get_schedule_status()["installed"])
            res = install_schedule(r"C:\Python\python.exe", dry_run=False)
            self.assertTrue(res["installed"])
            self.assertTrue(get_schedule_status()["installed"])
            uninstall_schedule(dry_run=False)
            self.assertFalse(get_schedule_status()["installed"])


if __name__ == "__main__":
    unittest.main()

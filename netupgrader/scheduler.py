"""Cross-platform OS scheduler management (macOS launchd, Linux cron, Windows Task Scheduler)."""

from __future__ import annotations

from pathlib import Path
import plistlib
import shlex
import subprocess
import sys

from netupgrader.config import get_data_dir


MACOS_HOURLY_LABEL = "com.netupgrader.speedtest"
MACOS_WEEKLY_LABEL = "com.netupgrader.weeklyreport"

CRON_BEGIN_MARKER = "# BEGIN NetUpgrader"
CRON_END_MARKER = "# END NetUpgrader"

WINDOWS_HOURLY_TASK = "NetUpgrader Hourly Speed Test"
WINDOWS_WEEKLY_TASK = "NetUpgrader Weekly Report"


def get_platform() -> str:
    """Return the normalized host platform: 'macos', 'windows', or 'linux'."""
    plat = sys.platform.lower()
    if plat == "darwin":
        return "macos"
    if plat.startswith("win"):
        return "windows"
    return "linux"


def _get_launch_agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def _get_logs_dir(data_dir: Path | None = None) -> Path:
    return get_data_dir(data_dir) / "logs"


def build_launchd_plist(
    python_executable: str,
    args: list[str],
    label: str,
    interval_seconds: int | None = None,
    calendar_interval: dict | None = None,
    log_dir: Path | None = None,
) -> str:
    """Generate a valid macOS launchd XML property list string."""
    effective_log_dir = log_dir if log_dir is not None else _get_logs_dir()
    payload: dict = {
        "Label": label,
        "ProgramArguments": [python_executable, *args],
        "RunAtLoad": False,
        "StandardOutPath": str(effective_log_dir / f"{label}.out.log"),
        "StandardErrorPath": str(effective_log_dir / f"{label}.err.log"),
        "EnvironmentVariables": {
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        },
    }
    if interval_seconds is not None:
        payload["StartInterval"] = int(interval_seconds)
    if calendar_interval is not None:
        payload["StartCalendarInterval"] = dict(calendar_interval)

    return plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=True).decode("utf-8")


def build_cron_entries(python_executable: str, data_dir: Path | None = None) -> str:
    """Build an idempotent crontab block for hourly speed tests and weekly email reports."""
    py_quoted = shlex.quote(python_executable)
    log_dir = _get_logs_dir(data_dir)
    test_log = shlex.quote(str(log_dir / "cron-test.log"))
    report_log = shlex.quote(str(log_dir / "cron-report.log"))
    data_dir_flag = f"--data-dir {shlex.quote(str(data_dir))} " if data_dir is not None else ""

    return "\n".join(
        [
            CRON_BEGIN_MARKER,
            f"0 * * * * {py_quoted} -m netupgrader {data_dir_flag}test >> {test_log} 2>&1",
            f"0 9 * * 0 {py_quoted} -m netupgrader {data_dir_flag}report --email --scheduled >> {report_log} 2>&1",
            CRON_END_MARKER,
        ]
    )


def _merge_cron_block(existing: str, block: str | None) -> str:
    """Replace or remove the NetUpgrader managed block inside an existing crontab string."""
    lines = existing.splitlines()
    kept: list[str] = []
    inside_block = False
    for line in lines:
        stripped = line.strip()
        if stripped == CRON_BEGIN_MARKER:
            inside_block = True
            continue
        if stripped == CRON_END_MARKER:
            inside_block = False
            continue
        if not inside_block:
            kept.append(line)

    # Trim trailing blank lines so repeated updates stay clean.
    while kept and not kept[-1].strip():
        kept.pop()

    if block:
        if kept:
            kept.append("")
        kept.append(block.strip())

    if not kept:
        return ""
    return "\n".join(kept) + "\n"


def build_windows_task_commands(python_executable: str, data_dir: Path | None = None) -> list[list[str]]:
    """Build schtasks commands to register hourly speed tests and weekly reports on Windows."""
    py_quoted = f'"{python_executable}"'
    data_dir_flag = f'--data-dir "{data_dir}" ' if data_dir is not None else ""
    return [
        [
            "schtasks",
            "/Create",
            "/F",
            "/SC",
            "HOURLY",
            "/MO",
            "1",
            "/TN",
            WINDOWS_HOURLY_TASK,
            "/TR",
            f"{py_quoted} -m netupgrader {data_dir_flag}test",
        ],
        [
            "schtasks",
            "/Create",
            "/F",
            "/SC",
            "WEEKLY",
            "/D",
            "SUN",
            "/ST",
            "09:00",
            "/TN",
            WINDOWS_WEEKLY_TASK,
            "/TR",
            f"{py_quoted} -m netupgrader {data_dir_flag}report --email --scheduled",
        ],
    ]


def _install_macos(py: str, dry_run: bool, data_dir: Path | None = None) -> dict:
    agents_dir = _get_launch_agents_dir()
    hourly_path = agents_dir / f"{MACOS_HOURLY_LABEL}.plist"
    weekly_path = agents_dir / f"{MACOS_WEEKLY_LABEL}.plist"
    log_dir = _get_logs_dir(data_dir)
    data_args = ["--data-dir", str(data_dir)] if data_dir is not None else []

    hourly_xml = build_launchd_plist(
        py,
        ["-m", "netupgrader", *data_args, "test"],
        label=MACOS_HOURLY_LABEL,
        interval_seconds=3600,
        log_dir=log_dir,
    )
    weekly_xml = build_launchd_plist(
        py,
        ["-m", "netupgrader", *data_args, "report", "--email", "--scheduled"],
        label=MACOS_WEEKLY_LABEL,
        calendar_interval={"Weekday": 0, "Hour": 9, "Minute": 0},
        log_dir=log_dir,
    )
    artifacts = {
        str(hourly_path): hourly_xml,
        str(weekly_path): weekly_xml,
    }

    if dry_run:
        return {
            "platform": "macos",
            "installed": False,
            "details": "Dry run: generated macOS LaunchAgent plists (no files written).",
            "artifacts": artifacts,
        }

    agents_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    hourly_path.write_text(hourly_xml, encoding="utf-8")
    weekly_path.write_text(weekly_xml, encoding="utf-8")

    errors: list[str] = []
    for plist_path in (hourly_path, weekly_path):
        try:
            subprocess.run(
                ["launchctl", "unload", str(plist_path)],
                check=False,
                capture_output=True,
                text=True,
            )
            res = subprocess.run(
                ["launchctl", "load", "-w", str(plist_path)],
                check=False,
                capture_output=True,
                text=True,
            )
            if res.returncode != 0:
                stderr = (res.stderr or res.stdout or "").strip()
                errors.append(f"{plist_path.name}: {stderr or f'exit code {res.returncode}'}")
        except OSError as exc:
            errors.append(f"{plist_path.name}: {exc}")

    if errors:
        return {
            "platform": "macos",
            "installed": False,
            "details": f"Wrote LaunchAgent plists, but launchctl reported errors: {'; '.join(errors)}",
            "artifacts": artifacts,
        }

    return {
        "platform": "macos",
        "installed": True,
        "details": f"Installed macOS LaunchAgents ({MACOS_HOURLY_LABEL} hourly, {MACOS_WEEKLY_LABEL} Sunday 9:00 AM).",
        "artifacts": artifacts,
    }


def _install_linux(py: str, dry_run: bool, data_dir: Path | None = None) -> dict:
    block = build_cron_entries(py, data_dir=data_dir)
    artifacts = {"crontab": block}

    if dry_run:
        return {
            "platform": "linux",
            "installed": False,
            "details": "Dry run: generated Linux crontab block (crontab unchanged).",
            "artifacts": artifacts,
        }

    _get_logs_dir(data_dir).mkdir(parents=True, exist_ok=True)
    try:
        current = subprocess.run(
            ["crontab", "-l"],
            check=False,
            capture_output=True,
            text=True,
        )
        existing_text = current.stdout if current.returncode == 0 else ""
        updated = _merge_cron_block(existing_text, block)
        write_res = subprocess.run(
            ["crontab", "-"],
            input=updated,
            check=False,
            capture_output=True,
            text=True,
        )
        if write_res.returncode != 0:
            err = (write_res.stderr or write_res.stdout or "").strip()
            return {
                "platform": "linux",
                "installed": False,
                "details": f"Failed to update crontab: {err or f'exit code {write_res.returncode}'}",
                "artifacts": artifacts,
            }
    except OSError as exc:
        return {
            "platform": "linux",
            "installed": False,
            "details": f"Could not invoke crontab: {exc}",
            "artifacts": artifacts,
        }

    return {
        "platform": "linux",
        "installed": True,
        "details": "Installed Linux crontab entries (hourly test at :00, weekly report Sunday 9:00 AM).",
        "artifacts": artifacts,
    }


def _install_windows(py: str, dry_run: bool, data_dir: Path | None = None) -> dict:
    commands = build_windows_task_commands(py, data_dir=data_dir)
    artifacts = {"commands": commands}

    if dry_run:
        return {
            "platform": "windows",
            "installed": False,
            "details": "Dry run: generated Windows schtasks commands (no tasks created).",
            "artifacts": artifacts,
        }

    errors: list[str] = []
    for cmd in commands:
        try:
            res = subprocess.run(cmd, check=False, capture_output=True, text=True)
            if res.returncode != 0:
                err = (res.stderr or res.stdout or "").strip()
                errors.append(err or f"schtasks exited with {res.returncode}")
        except OSError as exc:
            errors.append(str(exc))

    if errors:
        return {
            "platform": "windows",
            "installed": False,
            "details": f"Failed to register Windows Scheduled Tasks: {'; '.join(errors)}",
            "artifacts": artifacts,
        }

    return {
        "platform": "windows",
        "installed": True,
        "details": f"Installed Windows Scheduled Tasks ({WINDOWS_HOURLY_TASK} and {WINDOWS_WEEKLY_TASK}).",
        "artifacts": artifacts,
    }


def install_schedule(
    python_executable: str | None = None,
    dry_run: bool = False,
    data_dir: Path | None = None,
) -> dict:
    """Install hourly speed test and weekly report jobs for the current OS."""
    py = python_executable or sys.executable
    plat = get_platform()
    if plat == "macos":
        return _install_macos(py, dry_run=dry_run, data_dir=data_dir)
    if plat == "windows":
        return _install_windows(py, dry_run=dry_run, data_dir=data_dir)
    return _install_linux(py, dry_run=dry_run, data_dir=data_dir)


def uninstall_schedule(dry_run: bool = False) -> dict:
    """Remove NetUpgrader scheduled jobs for the current OS."""
    plat = get_platform()

    if plat == "macos":
        agents_dir = _get_launch_agents_dir()
        paths = [
            agents_dir / f"{MACOS_HOURLY_LABEL}.plist",
            agents_dir / f"{MACOS_WEEKLY_LABEL}.plist",
        ]
        artifacts = {"removed_paths": [str(p) for p in paths]}
        if dry_run:
            return {
                "platform": "macos",
                "installed": False,
                "details": "Dry run: would unload and remove macOS LaunchAgent plists.",
                "artifacts": artifacts,
            }
        for plist_path in paths:
            if plist_path.exists():
                try:
                    subprocess.run(
                        ["launchctl", "unload", str(plist_path)],
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                except OSError:
                    pass
                plist_path.unlink(missing_ok=True)
        return {
            "platform": "macos",
            "installed": False,
            "details": "Uninstalled macOS LaunchAgents.",
            "artifacts": artifacts,
        }

    if plat == "windows":
        commands = [
            ["schtasks", "/Delete", "/F", "/TN", WINDOWS_HOURLY_TASK],
            ["schtasks", "/Delete", "/F", "/TN", WINDOWS_WEEKLY_TASK],
        ]
        artifacts = {"commands": commands}
        if dry_run:
            return {
                "platform": "windows",
                "installed": False,
                "details": "Dry run: would delete Windows Scheduled Tasks.",
                "artifacts": artifacts,
            }
        for cmd in commands:
            try:
                subprocess.run(cmd, check=False, capture_output=True, text=True)
            except OSError:
                pass
        return {
            "platform": "windows",
            "installed": False,
            "details": "Uninstalled Windows Scheduled Tasks.",
            "artifacts": artifacts,
        }

    # Linux crontab
    artifacts = {"markers": [CRON_BEGIN_MARKER, CRON_END_MARKER]}
    if dry_run:
        return {
            "platform": "linux",
            "installed": False,
            "details": "Dry run: would remove NetUpgrader block from crontab.",
            "artifacts": artifacts,
        }
    try:
        current = subprocess.run(
            ["crontab", "-l"],
            check=False,
            capture_output=True,
            text=True,
        )
        if current.returncode == 0:
            cleaned = _merge_cron_block(current.stdout, None)
            subprocess.run(
                ["crontab", "-"],
                input=cleaned,
                check=False,
                capture_output=True,
                text=True,
            )
    except OSError as exc:
        return {
            "platform": "linux",
            "installed": False,
            "details": f"Could not update crontab: {exc}",
            "artifacts": artifacts,
        }
    return {
        "platform": "linux",
        "installed": False,
        "details": "Removed NetUpgrader entries from crontab.",
        "artifacts": artifacts,
    }


def get_schedule_status() -> dict:
    """Inspect whether NetUpgrader background jobs are currently installed."""
    plat = get_platform()

    if plat == "macos":
        agents_dir = _get_launch_agents_dir()
        hourly_exists = (agents_dir / f"{MACOS_HOURLY_LABEL}.plist").is_file()
        weekly_exists = (agents_dir / f"{MACOS_WEEKLY_LABEL}.plist").is_file()
        installed = hourly_exists and weekly_exists
        if installed:
            details = "macOS LaunchAgents installed (hourly speed test + weekly report)."
        elif hourly_exists or weekly_exists:
            details = "macOS LaunchAgents partially installed."
        else:
            details = "macOS LaunchAgents not installed."
        return {"platform": "macos", "installed": installed, "details": details}

    if plat == "windows":
        found = 0
        for task_name in (WINDOWS_HOURLY_TASK, WINDOWS_WEEKLY_TASK):
            try:
                res = subprocess.run(
                    ["schtasks", "/Query", "/TN", task_name],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if res.returncode == 0:
                    found += 1
            except OSError:
                return {
                    "platform": "windows",
                    "installed": False,
                    "details": "schtasks is not available on this system.",
                }
        installed = found == 2
        details = (
            "Windows Scheduled Tasks installed (hourly speed test + weekly report)."
            if installed
            else (
                "Windows Scheduled Tasks partially installed."
                if found == 1
                else "Windows Scheduled Tasks not installed."
            )
        )
        return {"platform": "windows", "installed": installed, "details": details}

    # Linux
    try:
        res = subprocess.run(
            ["crontab", "-l"],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return {
            "platform": "linux",
            "installed": False,
            "details": "crontab command is not available.",
        }

    text = res.stdout if res.returncode == 0 else ""
    installed = CRON_BEGIN_MARKER in text and CRON_END_MARKER in text
    details = (
        "Linux crontab entries installed (hourly speed test + weekly report)."
        if installed
        else "Linux crontab entries not installed."
    )
    return {"platform": "linux", "installed": installed, "details": details}

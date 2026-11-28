# Contributing to NetUpgrader

Thank you for your interest in improving **NetUpgrader (Internet Speed Watchdog)**! We welcome bug fixes, documentation improvements, new ISP directory entries, platform enhancements, and feature ideas.

## Local Development Setup

NetUpgrader requires **Python 3.10+** and has zero mandatory runtime dependencies (pure Python standard library).

```bash
git clone https://github.com/rxxusp/NetUpgrader.git
cd NetUpgrader

python3 -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1

pip install -e ".[dev]"
```

If you also want to test the optional `speedtest-cli` backend:

```bash
pip install -e ".[dev,speedtest]"
```

## Running Tests

Run the full test suite with `pytest`:

```bash
pytest -v
```

All unit tests mock network calls, SMTP connections, and OS scheduler commands so they run quickly, deterministically, and without touching your host system.

## Testing the Web UI and CLI Safely

Use `NETUPGRADER_HOME` to point NetUpgrader at a temporary folder so you never overwrite your own `~/.netupgrader` configuration or history:

```bash
NETUPGRADER_HOME=$(mktemp -d) netupgrader ui --port 8765
```

```bash
NETUPGRADER_HOME=$(mktemp -d) netupgrader status
```

## Project Layout

```text
NetUpgrader/
├── netupgrader/
│   ├── __init__.py          # Package version
│   ├── __main__.py          # `python -m netupgrader` entry point
│   ├── config.py            # Config dataclasses, ISP directory, persistence
│   ├── isp.py               # ISP auto-detection (ipinfo.io + fallback)
│   ├── network.py           # Wired vs Wi-Fi detection & busy-network check
│   ├── speedtest_runner.py  # Built-in Cloudflare engine + optional speedtest-cli
│   ├── storage.py           # Local CSV history, spreadsheet export, complaint state
│   ├── analyzer.py          # 14-day fairness analysis, hourly buckets, Wi-Fi note
│   ├── reporter.py          # Polite complaint drafts, weekly reports, next steps
│   ├── mailer.py            # SMTP delivery, presets, mandatory confirmation guard
│   ├── scheduler.py         # macOS launchd, Windows Task Scheduler, Linux cron
│   ├── cli.py               # Command-line interface & setup wizard
│   ├── web_ui.py            # Local stdlib HTTP server & JSON API
│   └── static/              # Vanilla HTML/CSS/JS Web UI (no build step)
├── tests/                   # Unit & integration tests
├── install.sh               # macOS & Linux one-line installer
├── install.ps1              # Windows PowerShell one-line installer
└── pyproject.toml           # PEP 621 package metadata
```

## Adding an ISP to the Built-In Directory

To add or update an ISP support email or regulator escalation link, edit `ISP_DIRECTORY` in `netupgrader/config.py` and add a matching lookup test in `tests/test_config_and_isp.py`. Please verify support email addresses and official regulator links before opening a pull request.

## Pull Request Guidelines

1. Keep runtime dependencies at zero — prefer the Python standard library so installation stays fast and reliable across macOS, Windows, and Linux.
2. Preserve core safety guarantees:
   - `confirm_before_send` must remain `True` by default and strictly enforced before sending complaints.
   - NetUpgrader must never auto-escalate to regulators or external services.
3. Add or update unit tests for your changes and confirm `pytest -v` passes.
4. Keep changes focused and describe what you tested in your PR description.

## License

By contributing to NetUpgrader, you agree that your contributions will be licensed under the [MIT License](LICENSE).

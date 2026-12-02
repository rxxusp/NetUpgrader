# NetUpgrader — Internet Speed Watchdog

[![CI](https://github.com/rxxusp/NetUpgrader/actions/workflows/ci.yml/badge.svg)](https://github.com/rxxusp/NetUpgrader/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)

**NetUpgrader** is a free, open-source, cross-platform watchdog that quietly checks your internet speed every hour, compares what you actually get against the plan you pay for, gives you clear weekly reports, and—only when the numbers fairly prove a persistent problem—drafts a polite, evidence-backed complaint email with a full CSV spreadsheet attached.

No noisy alerts, no surprise emails, no C extensions, and zero required third-party packages. Works on **macOS, Windows, and Linux** with Python 3.10+.

---

## Simple 1-Command Download & Install

### macOS & Linux

```bash
curl -fsSL https://raw.githubusercontent.com/rxxusp/NetUpgrader/main/install.sh | bash
```

### Windows (PowerShell)

```powershell
irm https://raw.githubusercontent.com/rxxusp/NetUpgrader/main/install.ps1 | iex
```

Both installers set up NetUpgrader in its own isolated environment (`~/.netupgrader/venv`) without touching your system Python packages.

Once installed, open the simple Web UI with a single command:

```bash
netupgrader
```

<details>
<summary>Other installation options (pip or git clone)</summary>

**Install directly with `pip`:**

```bash
pip install git+https://github.com/rxxusp/NetUpgrader.git
```

**Optional `speedtest-cli` engine** (NetUpgrader already includes a built-in zero-dependency Cloudflare speed test engine out of the box):

```bash
pip install "netupgrader[speedtest] @ git+https://github.com/rxxusp/NetUpgrader.git"
```

**Clone from source:**

```bash
git clone https://github.com/rxxusp/NetUpgrader.git
cd NetUpgrader
pip install -e .
```

</details>

---

## What NetUpgrader Does

- **Auto-detects your ISP:** Looks up your internet provider via `ipinfo.io` (with automatic fallback), lets you confirm or edit the name, and pre-fills the provider's support email from a built-in directory of 35+ major ISPs across the US, Canada, UK, EU, and Australia (Xfinity/Comcast, Spectrum, AT&T, Verizon, Cox, Frontier, CenturyLink/Lumen, Optimum, T-Mobile Home Internet, Starlink, Google Fiber, Astound, Ziply, Sonic, Rogers, Bell, Telus, Videotron, BT, Virgin Media, Sky Broadband, TalkTalk, Telstra, Optus, Deutsche Telekom, Orange, Free, KPN, and more).
- **Remembers your plan speed once:** Enter your advertised download and upload speeds during setup (Web UI or terminal wizard).
- **Runs hourly speed tests across Mac, Windows, and Linux:** Built-in Cloudflare engine with adaptive multi-stream bursts for gigabit lines, latency + jitter tracking, and optional `speedtest-cli` support. Stores every result locally in `~/.netupgrader/history.csv`.
- **Notes Wi-Fi vs. wired & skips VPN tunnels:** Records whether your computer was on Ethernet (`wired`), `wifi`, or `vpn`, breaks down wired vs. Wi-Fi averages in reports, automatically skips scheduled tests while on a VPN (`skip_on_vpn`, bypassable with `--force`), and warns if most tests were run over Wi-Fi.
- **Skips busy-network moments:** Checks active local network throughput first and skips the test if your computer is already busy downloading or uploading something large (configurable threshold, default `5.0 Mbps`).
- **Fair complaint threshold:** Never cries wolf over one slow evening. A complaint is only recommended when **all** fairness checks are met:
  1. A **14-day evaluation window** (configurable)
  2. At least **200 completed tests** (configurable; skipped busy-network/VPN runs don't count against your ISP)
  3. Average download speed is **below 80%** of your advertised plan speed (configurable)
- **Polite, factual complaints with CSV evidence:** Drafts a calm, concise email showing your plan speed, average, P10 (slow-hour), & worst speeds (% of advertised), plan consistency %, jitter, busiest slow hours, total test count, wired vs. Wi-Fi breakdown, and attaches a clean UTF-8 CSV spreadsheet that opens directly in Excel, Apple Numbers, or Google Sheets. Also supports one-click **Copy Email Text** and **Open in Email App** (`mailto:`) if you prefer not to configure SMTP.
- **Mandatory "Send it?" confirmation:** Enabled (`confirm_before_send = true`) by default and toggleable in Settings. NetUpgrader will **never** send a complaint email without your explicit confirmation unless you choose to turn that safeguard off.
- **Weekly reports — even when nothing is wrong:** View a clear summary in your terminal, in the Web UI, or delivered to your inbox every week so you always know how your connection is performing.
- **No automatic escalation:** If speeds stay below what you pay for, NetUpgrader suggests practical next steps you can take yourself (such as calling ISP retention/technical support with your CSV log or filing with your national regulator like the FCC, CRTC/CCTS, or Ofcom). It never files complaints or escalates automatically.

---

## Simple Web UI

Running `netupgrader` (or `netupgrader ui`) starts a local web dashboard at `http://127.0.0.1:8765` and opens it in your browser—no build tools, no accounts, and no external server required.

The dashboard is organized into four straightforward sections:

1. **Setup & Settings:** One-click ISP auto-detection, plan download/upload speed fields, VPN auto-skip and engine selection, optional email SMTP setup (with Gmail, Outlook, Yahoo, iCloud, Fastmail presets, and a **Send Test Email** button), the **"Always ask before sending complaint"** safety toggle, and one-click hourly background scheduling.
2. **Overview Cards:** Average download vs. promised plan (with consistency %, P10 slow-hour speed, jitter, and progress bar), connection quality & wired/Wi-Fi breakdown, and complaint readiness counter (e.g., `142 / 200 tests • 14-day window`), alongside **Run Speed Test Now**, **Export CSV**, and **Light/Dark/Auto Theme** controls.
3. **Speed Trend Chart, Hourly Profile & Recent Tests:** Download and upload speeds plotted against your promised plan line and the 80% threshold line with `24h`–`All` range filters, a local-time **Hourly Speed Profile** highlighting peak-hour congestion, and a recent test log with `Wired`, `Wi-Fi`, `VPN`, `Skipped`, and `Failed` badges.
4. **Weekly Report & Complaint Preview Modal:** Read or email your weekly summary, review suggested next steps, inspect the full polite complaint draft + CSV attachment, copy or open it in your default mail app without SMTP, or confirm explicitly before anything is sent.

---

## CLI Quick Reference

Prefer the terminal? Every feature is available from the command line:

| Command | Description |
| :--- | :--- |
| `netupgrader` | Launch the simple Web UI in your browser |
| `netupgrader ui [--host 127.0.0.1] [--port 8765] [--no-browser]` | Start the local Web UI with custom host/port options |
| `netupgrader setup` | Run the guided terminal setup wizard (ISP detection, plan speeds, email, scheduler) |
| `netupgrader test [--force] [--engine auto\|cloudflare\|speedtest] [--json]` | Run a single speed test now (`--force` bypasses VPN and busy-network checks) |
| `netupgrader status [--json]` | Print your plan speeds, recent averages, test count, scheduler state, and complaint readiness |
| `netupgrader report [--days 7] [--email] [--json]` | Print the weekly speed report in the terminal (and optionally email it) |
| `netupgrader complain [--yes] [--dry-run]` | Preview the complaint email + CSV attachment and confirm before sending |
| `netupgrader doctor [--json]` | Run local system, config, network, engine, email, and scheduler diagnostics |
| `netupgrader schedule install` | Set up automatic hourly speed tests + weekly reports for your OS |
| `netupgrader schedule status` | Check whether background scheduling is installed |
| `netupgrader schedule uninstall` | Remove the scheduled background jobs |
| `netupgrader export [--output path.csv]` | Export your recorded speed history to a clean spreadsheet CSV |

You can also invoke NetUpgrader via `python3 -m netupgrader <command>`.

---

## Automatic Background Scheduling

One command configures your operating system's native scheduler so tests run every hour automatically (plus a weekly report job on Sundays at 9:00 AM):

```bash
netupgrader schedule install
```

| Operating System | Native Scheduler Used |
| :--- | :--- |
| **macOS** | `launchd` user LaunchAgents (`~/Library/LaunchAgents/`) |
| **Windows** | Windows Task Scheduler (`schtasks`) |
| **Linux** | User `crontab` (cleanly managed `# BEGIN NetUpgrader` / `# END NetUpgrader` block) |

Check or remove the schedule anytime with `netupgrader schedule status` or `netupgrader schedule uninstall`.

---

## Email Setup (Optional)

Email is only needed if you want NetUpgrader to send weekly report emails or deliver complaint emails directly from your address.

- Built-in SMTP presets for **Gmail**, **Outlook / Microsoft 365**, **Yahoo**, **iCloud**, and **Fastmail** (plus custom SMTP servers).
- For providers with 2FA (like Gmail or iCloud), generate an **App Password** rather than using your main login password.
- If you prefer not to save your email password in `config.json`, leave it blank and set the `NETUPGRADER_EMAIL_PASSWORD` environment variable instead.

---

## Privacy & Safety

- **100% local storage:** All configuration, test history, exports, and complaint drafts stay on your machine in `~/.netupgrader/` (override the location anytime with the `NETUPGRADER_HOME` environment variable).
- **Zero telemetry:** NetUpgrader has no analytics, tracking, or central server. The only external network requests are ISP lookup (`ipinfo.io` / `ip-api.com`), speed tests (Cloudflare or optional `speedtest-cli`), and SMTP email delivery when you configure and trigger it.
- **Built-in sending guard:** Complaint sending is strictly blocked unless you explicitly confirm (or deliberately disable `confirm_before_send`).
- **Human-in-the-loop escalation:** NetUpgrader never contacts regulators or third parties on your behalf.

---

## Development & Contributing

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for local setup, architecture notes, and how to run the test suite:

```bash
pip install -e ".[dev]"
pytest -v
```

## License

NetUpgrader is open-source software licensed under the [MIT License](LICENSE).

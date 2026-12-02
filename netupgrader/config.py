"""Configuration models, persistence, and ISP directory for NetUpgrader."""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


ISP_DIRECTORY: list[dict[str, Any]] = [
    {
        "name": "Comcast / Xfinity",
        "aliases": [
            "comcast",
            "xfinity",
            "comcast cable",
            "comcast cable communications",
            "comcast business",
        ],
        "support_email": "we_can_help@cable.comcast.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Spectrum / Charter",
        "aliases": [
            "spectrum",
            "charter",
            "charter communications",
            "time warner cable",
            "bright house",
            "bright house networks",
        ],
        "support_email": "support@spectrum.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "AT&T Internet",
        "aliases": [
            "at&t",
            "att",
            "at&t services",
            "at&t internet",
            "at&t fiber",
            "sbc internet",
            "bellsouth",
        ],
        "support_email": "support@att.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Verizon Fios / Home Internet",
        "aliases": [
            "verizon",
            "verizon fios",
            "verizon business",
            "verizon internet",
            "verizon online",
            "mci communications",
        ],
        "support_email": "support@verizon.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Cox Communications",
        "aliases": [
            "cox",
            "cox communications",
            "cox internet",
            "cox high speed internet",
        ],
        "support_email": "cox.help@cox.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Frontier Communications",
        "aliases": [
            "frontier",
            "frontier communications",
            "frontier fiber",
            "citizens communications",
        ],
        "support_email": "support@ftr.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "CenturyLink / Lumen",
        "aliases": [
            "centurylink",
            "lumen",
            "lumen technologies",
            "quantum fiber",
            "qwest",
            "embarq",
            "level 3",
        ],
        "support_email": "talktous@centurylink.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Optimum / Altice",
        "aliases": [
            "optimum",
            "altice",
            "altice usa",
            "cablevision",
            "suddenlink",
        ],
        "support_email": "support@optimum.net",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "T-Mobile Home Internet",
        "aliases": [
            "t-mobile",
            "tmobile",
            "t-mobile usa",
            "t-mobile home internet",
        ],
        "support_email": "support@t-mobile.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Starlink",
        "aliases": [
            "starlink",
            "spacex",
            "space exploration technologies",
            "spacex starlink",
        ],
        "support_email": "starlinkresolutions@spacex.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Mediacom",
        "aliases": [
            "mediacom",
            "mediacom communications",
            "xtream",
            "xtream powered by mediacom",
        ],
        "support_email": "totalcare@mediacomcc.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Windstream / Kinetic",
        "aliases": [
            "windstream",
            "kinetic",
            "windstream communications",
            "kinetic by windstream",
        ],
        "support_email": "support@windstream.net",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Google Fiber",
        "aliases": [
            "google fiber",
            "gfiber",
            "google fiber inc",
            "webpass",
        ],
        "support_email": "fiber-support@google.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Rogers Communications",
        "aliases": [
            "rogers",
            "rogers communications",
            "rogers cable",
            "shaw",
            "shaw communications",
        ],
        "support_email": "support@rci.rogers.com",
        "country": "CA",
        "escalation_label": "CCTS Telecom Complaints",
        "escalation_url": "https://www.ccts-cprst.ca/for-consumers/complaints/",
    },
    {
        "name": "Bell Canada",
        "aliases": [
            "bell",
            "bell canada",
            "bell aliant",
            "bell fibe",
            "bell mts",
        ],
        "support_email": "support@bell.ca",
        "country": "CA",
        "escalation_label": "CCTS Telecom Complaints",
        "escalation_url": "https://www.ccts-cprst.ca/for-consumers/complaints/",
    },
    {
        "name": "Telus Communications",
        "aliases": [
            "telus",
            "telus communications",
            "telus purefibre",
        ],
        "support_email": "support@telus.com",
        "country": "CA",
        "escalation_label": "CCTS Telecom Complaints",
        "escalation_url": "https://www.ccts-cprst.ca/for-consumers/complaints/",
    },
    {
        "name": "BT Broadband",
        "aliases": [
            "bt",
            "bt broadband",
            "british telecom",
            "british telecommunications",
            "bt group",
            "ee broadband",
            "ee limited",
        ],
        "support_email": "complaints@bt.com",
        "country": "UK",
        "escalation_label": "Ofcom / Communications Ombudsman",
        "escalation_url": "https://www.ofcom.org.uk/complaints/complain-about-phones-or-internet-services",
    },
    {
        "name": "Virgin Media",
        "aliases": [
            "virgin media",
            "virgin media o2",
            "ntl",
            "telewest",
        ],
        "support_email": "complaints@virginmedia.co.uk",
        "country": "UK",
        "escalation_label": "Ofcom / Communications Ombudsman",
        "escalation_url": "https://www.ofcom.org.uk/complaints/complain-about-phones-or-internet-services",
    },
    {
        "name": "Sky Broadband",
        "aliases": [
            "sky",
            "sky uk",
            "sky broadband",
            "bskyb",
        ],
        "support_email": "mysky@sky.uk",
        "country": "UK",
        "escalation_label": "Ofcom / Communications Ombudsman",
        "escalation_url": "https://www.ofcom.org.uk/complaints/complain-about-phones-or-internet-services",
    },
    {
        "name": "Vodafone Broadband",
        "aliases": [
            "vodafone",
            "vodafone uk",
            "vodafone broadband",
            "vodafone germany",
            "vodafone gmbh",
            "kabel deutschland",
        ],
        "support_email": "complaints@vodafone.co.uk",
        "country": "UK",
        "escalation_label": "Ofcom / National Telecom Regulator",
        "escalation_url": "https://www.ofcom.org.uk/complaints/complain-about-phones-or-internet-services",
    },
    {
        "name": "Deutsche Telekom",
        "aliases": [
            "deutsche telekom",
            "telekom",
            "telekom deutschland",
            "t-online",
        ],
        "support_email": "kundenservice@telekom.de",
        "country": "DE",
        "escalation_label": "Bundesnetzagentur",
        "escalation_url": "https://www.bundesnetzagentur.de/DE/Vportal/AnfragenBeschwerden/start.html",
    },
    {
        "name": "Orange",
        "aliases": [
            "orange",
            "orange s.a.",
            "france telecom",
        ],
        "support_email": "service.client@orange.fr",
        "country": "FR",
        "escalation_label": "Arcep Consumer Portal",
        "escalation_url": "https://jalerte.arcep.fr/",
    },
    {
        "name": "Astound Broadband",
        "aliases": [
            "astound",
            "astound broadband",
            "rcn",
            "grande",
            "wave broadband",
        ],
        "support_email": "ask@astound.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Breezeline",
        "aliases": [
            "breezeline",
            "atlantic broadband",
        ],
        "support_email": "support@breezeline.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Consolidated / Fidium Fiber",
        "aliases": [
            "consolidated communications",
            "fidium",
            "fidium fiber",
        ],
        "support_email": "support@fidiumfiber.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Metronet",
        "aliases": [
            "metronet",
            "metronet fiber",
        ],
        "support_email": "customer_service@metronet.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Ziply Fiber",
        "aliases": [
            "ziply",
            "ziply fiber",
        ],
        "support_email": "support@ziplyfiber.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Sonic",
        "aliases": [
            "sonic",
            "sonic.net",
            "sonic telecom",
        ],
        "support_email": "support@sonic.com",
        "country": "US",
        "escalation_label": "FCC Consumer Complaints",
        "escalation_url": "https://consumercomplaints.fcc.gov",
    },
    {
        "name": "Videotron",
        "aliases": [
            "videotron",
            "vidéotron",
            "videotron ltee",
        ],
        "support_email": "service@videotron.ca",
        "country": "CA",
        "escalation_label": "CCTS Telecom Complaints",
        "escalation_url": "https://www.ccts-cprst.ca/for-consumers/complaints/",
    },
    {
        "name": "TalkTalk",
        "aliases": [
            "talktalk",
            "talktalk telecom",
        ],
        "support_email": "concerns@talktalkplc.com",
        "country": "UK",
        "escalation_label": "Ofcom / Communications Ombudsman",
        "escalation_url": "https://www.ofcom.org.uk/complaints/complain-about-phones-or-internet-services",
    },
    {
        "name": "Plusnet",
        "aliases": [
            "plusnet",
            "plusnet plc",
        ],
        "support_email": "complaints@plus.net",
        "country": "UK",
        "escalation_label": "Ofcom / Communications Ombudsman",
        "escalation_url": "https://www.ofcom.org.uk/complaints/complain-about-phones-or-internet-services",
    },
    {
        "name": "Telstra",
        "aliases": [
            "telstra",
            "telstra internet",
            "telstra corporation",
        ],
        "support_email": "complaints@team.telstra.com",
        "country": "AU",
        "escalation_label": "Telecommunications Industry Ombudsman (TIO)",
        "escalation_url": "https://www.tio.com.au/complaints",
    },
    {
        "name": "Optus",
        "aliases": [
            "optus",
            "singtel optus",
            "optus internet",
        ],
        "support_email": "complaints@optus.com.au",
        "country": "AU",
        "escalation_label": "Telecommunications Industry Ombudsman (TIO)",
        "escalation_url": "https://www.tio.com.au/complaints",
    },
    {
        "name": "Aussie Broadband",
        "aliases": [
            "aussie broadband",
            "aussiebroadband",
        ],
        "support_email": "support@aussiebroadband.com.au",
        "country": "AU",
        "escalation_label": "Telecommunications Industry Ombudsman (TIO)",
        "escalation_url": "https://www.tio.com.au/complaints",
    },
    {
        "name": "Free (Iliad)",
        "aliases": [
            "free sas",
            "freebox",
            "proxad",
            "iliad",
        ],
        "support_email": "assistance@free.fr",
        "country": "FR",
        "escalation_label": "Arcep Consumer Portal",
        "escalation_url": "https://jalerte.arcep.fr/",
    },
    {
        "name": "KPN",
        "aliases": [
            "kpn",
            "kpn b.v.",
            "koninklijke kpn",
        ],
        "support_email": "klantenservice@kpn.com",
        "country": "NL",
        "escalation_label": "ACM ConsuWijzer",
        "escalation_url": "https://www.consuwijzer.nl/",
    },
]


def get_data_dir(data_dir: Path | None = None) -> Path:
    """Return the NetUpgrader data directory.

    Precedence:
    1. Explicit ``data_dir`` argument
    2. ``NETUPGRADER_HOME`` environment variable (if set and non-empty)
    3. ``~/.netupgrader``
    """
    if data_dir is not None:
        return Path(data_dir).expanduser()
    env_home = os.environ.get("NETUPGRADER_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser()
    return Path.home() / ".netupgrader"


def _normalize_match_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def find_isp_entry(provider_name: str) -> dict[str, Any] | None:
    """Find a matching entry in :data:`ISP_DIRECTORY` (case-insensitive).

    Checks exact matches on name/aliases first, then word-boundary substring
    matches (favoring the longest matching alias/name to prevent false hits).
    """
    if not provider_name or not isinstance(provider_name, str):
        return None
    query = _normalize_match_text(provider_name)
    if not query:
        return None

    # Pass 1: exact match on name or any alias
    for entry in ISP_DIRECTORY:
        if _normalize_match_text(entry["name"]) == query:
            return entry
        for alias in entry.get("aliases", []):
            if _normalize_match_text(alias) == query:
                return entry

    # Pass 2: word-boundary containment (longest match wins)
    best_entry: dict[str, Any] | None = None
    best_len = 0
    for entry in ISP_DIRECTORY:
        candidates = [entry["name"], *entry.get("aliases", [])]
        for candidate in candidates:
            norm = _normalize_match_text(candidate)
            if not norm:
                continue
            pattern = rf"(?<![a-z0-9]){re.escape(norm)}(?![a-z0-9])"
            if re.search(pattern, query):
                if len(norm) > best_len:
                    best_len = len(norm)
                    best_entry = entry
            elif len(query) >= 3:
                rev_pattern = rf"(?<![a-z0-9]){re.escape(query)}(?![a-z0-9])"
                if re.search(rev_pattern, norm):
                    if len(query) > best_len:
                        best_len = len(query)
                        best_entry = entry
    return best_entry


def _to_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "y", "on"}:
            return True
        if lowered in {"false", "0", "no", "n", "off", ""}:
            return False
    return default


def _to_float(value: Any, default: float) -> float:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _to_int(value: Any, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@dataclass
class EmailConfig:
    """SMTP configuration for optional weekly reports and complaint delivery."""

    enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = 587
    use_tls: bool = True
    use_ssl: bool = False
    username: str = ""
    password: str = ""
    from_address: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.enabled),
            "smtp_host": str(self.smtp_host),
            "smtp_port": int(self.smtp_port),
            "use_tls": bool(self.use_tls),
            "use_ssl": bool(self.use_ssl),
            "username": str(self.username),
            "password": str(self.password),
            "from_address": str(self.from_address),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "EmailConfig":
        if not isinstance(data, dict):
            return cls()
        return cls(
            enabled=_to_bool(data.get("enabled"), False),
            smtp_host=str(data.get("smtp_host", "") or ""),
            smtp_port=_to_int(data.get("smtp_port"), 587),
            use_tls=_to_bool(data.get("use_tls"), True),
            use_ssl=_to_bool(data.get("use_ssl"), False),
            username=str(data.get("username", "") or ""),
            password=str(data.get("password", "") or ""),
            from_address=str(data.get("from_address", "") or ""),
        )


def _normalize_engine(value: Any) -> str:
    cleaned = str(value or "auto").strip().lower()
    if cleaned in {"auto", "cloudflare", "speedtest"}:
        return cleaned
    if cleaned == "speedtest-cli":
        return "speedtest"
    return "auto"


@dataclass
class Config:
    """Persistent user configuration for NetUpgrader."""

    provider_name: str = ""
    provider_email: str = ""
    detected_ip: str = ""
    plan_download_mbps: float = 0.0
    plan_upload_mbps: float = 0.0
    evaluation_days: int = 14
    threshold_percent: float = 80.0
    min_tests: int = 200
    confirm_before_send: bool = True
    busy_threshold_mbps: float = 5.0
    weekly_report_email: bool = False
    customer_name: str = ""
    account_number: str = ""
    country: str = "US"
    setup_complete: bool = False
    email: EmailConfig = field(default_factory=EmailConfig)
    skip_on_vpn: bool = True
    preferred_engine: str = "auto"

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_name": str(self.provider_name),
            "provider_email": str(self.provider_email),
            "detected_ip": str(self.detected_ip),
            "plan_download_mbps": float(self.plan_download_mbps),
            "plan_upload_mbps": float(self.plan_upload_mbps),
            "evaluation_days": int(self.evaluation_days),
            "threshold_percent": float(self.threshold_percent),
            "min_tests": int(self.min_tests),
            "confirm_before_send": bool(self.confirm_before_send),
            "busy_threshold_mbps": float(self.busy_threshold_mbps),
            "weekly_report_email": bool(self.weekly_report_email),
            "customer_name": str(self.customer_name),
            "account_number": str(self.account_number),
            "country": str(self.country),
            "setup_complete": bool(self.setup_complete),
            "email": self.email.to_dict() if isinstance(self.email, EmailConfig) else EmailConfig.from_dict(self.email).to_dict(),
            "skip_on_vpn": bool(self.skip_on_vpn),
            "preferred_engine": _normalize_engine(self.preferred_engine),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Config":
        if not isinstance(data, dict):
            return cls()
        raw_email = data.get("email")
        email_cfg = raw_email if isinstance(raw_email, EmailConfig) else EmailConfig.from_dict(raw_email)
        return cls(
            provider_name=str(data.get("provider_name", "") or ""),
            provider_email=str(data.get("provider_email", "") or ""),
            detected_ip=str(data.get("detected_ip", "") or ""),
            plan_download_mbps=_to_float(data.get("plan_download_mbps"), 0.0),
            plan_upload_mbps=_to_float(data.get("plan_upload_mbps"), 0.0),
            evaluation_days=_to_int(data.get("evaluation_days"), 14),
            threshold_percent=_to_float(data.get("threshold_percent"), 80.0),
            min_tests=_to_int(data.get("min_tests"), 200),
            confirm_before_send=_to_bool(data.get("confirm_before_send"), True),
            busy_threshold_mbps=_to_float(data.get("busy_threshold_mbps"), 5.0),
            weekly_report_email=_to_bool(data.get("weekly_report_email"), False),
            customer_name=str(data.get("customer_name", "") or ""),
            account_number=str(data.get("account_number", "") or ""),
            country=str(data.get("country", "US") or "US"),
            setup_complete=_to_bool(data.get("setup_complete"), False),
            email=email_cfg,
            skip_on_vpn=_to_bool(data.get("skip_on_vpn"), True),
            preferred_engine=_normalize_engine(data.get("preferred_engine")),
        )


def get_config_path(data_dir: Path | None = None) -> Path:
    """Return the path to ``config.json``."""
    return get_data_dir(data_dir) / "config.json"


def config_exists(data_dir: Path | None = None) -> bool:
    """Return True if a saved configuration file exists."""
    return get_config_path(data_dir).is_file()


def load_config(data_dir: Path | None = None) -> Config:
    """Load configuration from disk, returning defaults if none exists yet."""
    path = get_config_path(data_dir)
    if not path.is_file():
        return Config()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Failed to read configuration from {path}: {exc}") from exc
    return Config.from_dict(raw)


def save_config(config: Config, data_dir: Path | None = None) -> Path:
    """Atomically save configuration to ``config.json`` and return its path."""
    path = get_config_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(config.to_dict(), indent=2, sort_keys=False) + "\n"

    fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        if os.name != "nt":
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path

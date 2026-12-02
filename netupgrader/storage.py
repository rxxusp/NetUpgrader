"""CSV history storage, spreadsheet export, and complaint state persistence."""

from __future__ import annotations

import csv
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from netupgrader.config import get_data_dir
from netupgrader.speedtest_runner import SpeedTestResult


CSV_FIELDS = [
    "timestamp",
    "download_mbps",
    "upload_mbps",
    "ping_ms",
    "server_name",
    "connection_type",
    "skipped",
    "skip_reason",
    "busy_mbps",
    "engine",
    "jitter_ms",
    "error",
]

_SPREADSHEET_HEADERS = [
    "Timestamp (UTC)",
    "Download (Mbps)",
    "Upload (Mbps)",
    "Ping (ms)",
    "Test Server",
    "Connection Type",
    "Skipped",
    "Skip Reason",
    "Background Traffic (Mbps)",
    "Test Engine",
    "Jitter (ms)",
    "Error",
]

_CONNECTION_LABELS = {
    "wired": "Wired",
    "wifi": "Wi-Fi",
    "vpn": "VPN",
    "unknown": "Unknown",
}


def get_history_path(data_dir: Path | None = None) -> Path:
    """Return the path to the append-only speed test history CSV."""
    return get_data_dir(data_dir) / "history.csv"


def _get_pending_complaint_path(data_dir: Path | None = None) -> Path:
    return get_data_dir(data_dir) / "pending_complaint.json"


def _get_sent_complaints_path(data_dir: Path | None = None) -> Path:
    return get_data_dir(data_dir) / "sent_complaints.json"


def _write_json_atomic(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, sort_keys=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def _parse_iso_timestamp(ts: str) -> datetime | None:
    if not ts:
        return None
    normalized = ts.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _rewrite_history_atomic(path: Path, results: list[SpeedTestResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".history-", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
            writer.writeheader()
            for item in results:
                writer.writerow(item.to_dict())
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def append_result(result: SpeedTestResult, data_dir: Path | None = None) -> Path:
    """Append a :class:`SpeedTestResult` row to ``history.csv``, migrating older schemas."""
    path = get_history_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    file_nonempty = path.is_file() and path.stat().st_size > 0

    if file_nonempty:
        existing_header: list[str] = []
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.reader(handle)
            try:
                existing_header = next(reader)
            except StopIteration:
                existing_header = []
        if existing_header != CSV_FIELDS:
            existing_rows = load_results(data_dir=data_dir, include_skipped=True)
            existing_rows.append(result)
            _rewrite_history_atomic(path, existing_rows)
            return path

    row = result.to_dict()
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
        if not file_nonempty:
            writer.writeheader()
        writer.writerow(row)
    return path


def load_results(
    data_dir: Path | None = None,
    days: int | None = None,
    include_skipped: bool = True,
) -> list[SpeedTestResult]:
    """Load speed test results from ``history.csv`` with optional filters."""
    path = get_history_path(data_dir)
    if not path.is_file():
        return []

    cutoff: datetime | None = None
    if days is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    results: list[SpeedTestResult] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            if not row or not any(row.values()):
                continue
            item = SpeedTestResult.from_dict(row)
            if not include_skipped and item.skipped:
                continue
            if cutoff is not None:
                parsed_ts = _parse_iso_timestamp(item.timestamp)
                if parsed_ts is None or parsed_ts < cutoff:
                    continue
            results.append(item)
    return results


def export_spreadsheet(
    results: list[SpeedTestResult],
    dest_path: Path | None = None,
    data_dir: Path | None = None,
) -> Path:
    """Export speed test results to a UTF-8 BOM CSV spreadsheet.

    Uses ``utf-8-sig`` encoding and human-readable headers so Excel, Apple
    Numbers, and Google Sheets open the file cleanly with zero garbled symbols.
    """
    if dest_path is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out_path = get_data_dir(data_dir) / "exports" / f"netupgrader_speed_log_{stamp}.csv"
    else:
        out_path = Path(dest_path).expanduser()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(_SPREADSHEET_HEADERS)
        for item in results:
            conn_label = _CONNECTION_LABELS.get(item.connection_type.lower(), item.connection_type)
            writer.writerow(
                [
                    item.timestamp,
                    f"{item.download_mbps:.2f}",
                    f"{item.upload_mbps:.2f}",
                    f"{item.ping_ms:.2f}",
                    item.server_name,
                    conn_label,
                    "Yes" if item.skipped else "No",
                    item.skip_reason,
                    f"{item.busy_mbps:.2f}",
                    item.engine,
                    f"{item.jitter_ms:.2f}",
                    item.error,
                ]
            )
    return out_path


def save_pending_complaint(complaint: dict[str, Any], data_dir: Path | None = None) -> Path:
    """Save a pending complaint draft awaiting explicit user confirmation."""
    return _write_json_atomic(_get_pending_complaint_path(data_dir), complaint)


def load_pending_complaint(data_dir: Path | None = None) -> dict[str, Any] | None:
    """Load the pending complaint draft, or ``None`` if none is queued."""
    path = _get_pending_complaint_path(data_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def clear_pending_complaint(data_dir: Path | None = None) -> None:
    """Remove any queued pending complaint draft."""
    path = _get_pending_complaint_path(data_dir)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def load_sent_complaints(data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return the list of previously sent complaints (oldest first)."""
    path = _get_sent_complaints_path(data_dir)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def record_sent_complaint(record: dict[str, Any], data_dir: Path | None = None) -> Path:
    """Append a sent complaint record to ``sent_complaints.json``."""
    entries = load_sent_complaints(data_dir)
    entry = dict(record)
    entry.setdefault("sent_at", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    entries.append(entry)
    return _write_json_atomic(_get_sent_complaints_path(data_dir), entries)

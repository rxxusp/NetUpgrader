"""Cross-platform connection type detection and background traffic monitoring."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path


_WIFI_KEYWORDS = ("wi-fi", "wifi", "airport", "wireless", "wlan", "802.11")
_WIRED_KEYWORDS = ("ethernet", "thunderbolt", "lan", "usb", "dock", "802.3", "wired")
_VPN_KEYWORDS = (
    "vpn",
    "wireguard",
    "tailscale",
    "wintun",
    "tap-windows",
    "nordlynx",
    "zerotier",
    "anyconnect",
    "openvpn",
    "ipsec",
    "protonvpn",
    "mullvad",
    "tunnel",
)
_VPN_WORD_RE = re.compile(r"(?<![a-z0-9])(tun|tap|ppp)(?![a-z0-9])")
_VPN_IFACE_PREFIXES = ("utun", "tun", "tap", "wg", "ppp", "ipsec", "tailscale", "nordlynx", "zt", "proton")


def _run_cmd(args: list[str], timeout: float = 4.0) -> str | None:
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if completed.returncode != 0:
            return None
        return completed.stdout
    except Exception:
        return None


def _classify_label(label: str) -> str:
    lowered = label.lower()
    if any(k in lowered for k in _VPN_KEYWORDS) or _VPN_WORD_RE.search(lowered):
        return "vpn"
    if any(k in lowered for k in _WIFI_KEYWORDS):
        return "wifi"
    if any(k in lowered for k in _WIRED_KEYWORDS):
        return "wired"
    return "unknown"


def _parse_default_route_macos(route_output: str) -> str | None:
    match = re.search(r"^\s*interface:\s*(\S+)", route_output, re.MULTILINE)
    return match.group(1).strip() if match else None


def _parse_macos_hardware_ports(ports_output: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    current_port: str | None = None
    for line in ports_output.splitlines():
        port_match = re.match(r"^\s*Hardware Port:\s*(.+)$", line)
        if port_match:
            current_port = port_match.group(1).strip()
            continue
        dev_match = re.match(r"^\s*Device:\s*(\S+)", line)
        if dev_match and current_port:
            mapping[dev_match.group(1).strip()] = current_port
            current_port = None
    return mapping


def _detect_macos_connection_type() -> str:
    route_out = _run_cmd(["route", "-n", "get", "default"]) or _run_cmd(["route", "get", "default"])
    if not route_out:
        return "unknown"
    iface = _parse_default_route_macos(route_out)
    if not iface:
        return "unknown"
    if iface.lower().startswith(_VPN_IFACE_PREFIXES):
        return "vpn"

    ports_out = _run_cmd(["networksetup", "-listallhardwareports"])
    if ports_out:
        ports = _parse_macos_hardware_ports(ports_out)
        if iface in ports:
            kind = _classify_label(ports[iface])
            if kind != "unknown":
                return kind

    airport_out = _run_cmd(["networksetup", "-getairportnetwork", iface])
    if airport_out and "not a wi-fi interface" not in airport_out.lower():
        if "current wi-fi network" in airport_out.lower():
            return "wifi"
    return "unknown"


def _parse_default_route_linux(route_output: str) -> str | None:
    match = re.search(r"\bdev\s+(\S+)", route_output)
    return match.group(1).strip() if match else None


def _detect_linux_connection_type(sys_net_root: Path = Path("/sys/class/net")) -> str:
    route_out = _run_cmd(["ip", "route", "get", "1.1.1.1"]) or _run_cmd(["ip", "route", "show", "default"])
    if not route_out:
        return "unknown"
    iface = _parse_default_route_linux(route_out)
    if not iface:
        return "unknown"

    iface_dir = sys_net_root / iface
    lowered = iface.lower()
    if lowered.startswith(_VPN_IFACE_PREFIXES) or (iface_dir / "tun_flags").exists():
        return "vpn"
    if (iface_dir / "wireless").exists() or (iface_dir / "phy80211").exists():
        return "wifi"

    uevent_path = iface_dir / "uevent"
    if uevent_path.is_file():
        try:
            uevent_text = uevent_path.read_text(encoding="utf-8", errors="ignore")
            if "DEVTYPE=wlan" in uevent_text:
                return "wifi"
        except OSError:
            pass

    if lowered.startswith(("wl", "wlan", "wifi", "ath", "ra")):
        return "wifi"
    if lowered.startswith(("eth", "enp", "eno", "ens", "enx", "em")):
        return "wired"

    type_path = iface_dir / "type"
    if type_path.is_file():
        try:
            iface_type = type_path.read_text(encoding="utf-8", errors="ignore").strip()
            if iface_type == "65534":
                return "vpn"
            if iface_type == "1":
                return "wired"
        except OSError:
            pass

    return "unknown"


def _classify_windows_adapter_json(raw_json: str) -> str:
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError:
        return "unknown"
    if isinstance(data, list) and data:
        data = data[0]
    if not isinstance(data, dict):
        return "unknown"

    combined = " ".join(
        str(data.get(key, "") or "")
        for key in ("PhysicalMediaType", "MediaType", "InterfaceDescription", "Name")
    )
    return _classify_label(combined)


def _detect_windows_connection_type() -> str:
    ps_script = (
        "$r = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue "
        "| Sort-Object RouteMetric,InterfaceMetric | Select-Object -First 1; "
        "if ($r) { Get-NetAdapter -InterfaceIndex $r.InterfaceIndex -ErrorAction SilentlyContinue "
        "| Select-Object Name,InterfaceDescription,MediaType,PhysicalMediaType | ConvertTo-Json -Compress }"
    )
    ps_out = _run_cmd(["powershell", "-NoProfile", "-Command", ps_script], timeout=6.0)
    if ps_out and ps_out.strip():
        kind = _classify_windows_adapter_json(ps_out.strip())
        if kind != "unknown":
            return kind

    wlan_out = _run_cmd(["netsh", "wlan", "show", "interfaces"])
    if wlan_out:
        if re.search(r"^\s*State\s*:\s*connected\b", wlan_out, re.IGNORECASE | re.MULTILINE):
            return "wifi"
    return "unknown"


def detect_connection_type() -> str:
    """Detect active default-route connection type: ``"wired"``, ``"wifi"``, ``"vpn"``, or ``"unknown"``."""
    try:
        if sys.platform == "darwin":
            return _detect_macos_connection_type()
        if sys.platform.startswith("linux"):
            return _detect_linux_connection_type()
        if sys.platform == "win32" or os.name == "nt":
            return _detect_windows_connection_type()
        return "unknown"
    except Exception:
        return "unknown"


def _parse_proc_net_dev(content: str) -> int:
    total = 0
    for line in content.splitlines()[2:]:
        if ":" not in line:
            continue
        iface, rest = line.split(":", 1)
        iface_name = iface.strip()
        if not iface_name or iface_name == "lo" or iface_name.startswith("lo"):
            continue
        fields = rest.split()
        if len(fields) < 9:
            continue
        try:
            rx_bytes = int(fields[0])
            tx_bytes = int(fields[8])
            total += rx_bytes + tx_bytes
        except ValueError:
            continue
    return total


def _parse_macos_netstat_ib(output: str) -> int:
    total = 0
    seen_interfaces: set[str] = set()
    for line in output.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 10:
            continue
        name = parts[0].rstrip("*")
        network = parts[2]
        if not network.startswith("<Link#"):
            continue
        if name.startswith("lo"):
            continue
        if name in seen_interfaces:
            continue
        # From the right: [-7]=Ipkts [-6]=Ierrs [-5]=Ibytes [-4]=Opkts [-3]=Oerrs [-2]=Obytes [-1]=Coll
        try:
            ibytes = int(parts[-5])
            obytes = int(parts[-2])
        except ValueError:
            continue
        seen_interfaces.add(name)
        total += ibytes + obytes
    return total


def _parse_windows_net_stats(output: str) -> int | None:
    text = output.strip()
    if not text:
        return None
    try:
        return int(float(text.splitlines()[-1].strip()))
    except ValueError:
        return None


def _read_total_network_bytes() -> int | None:
    """Read cumulative RX+TX bytes across non-loopback interfaces."""
    # Optional psutil fast path if installed
    try:
        import psutil  # type: ignore[import-not-found]

        counters = psutil.net_io_counters(pernic=True)
        if counters:
            total = 0
            for nic, stats in counters.items():
                lowered = nic.lower()
                if lowered == "lo" or lowered.startswith("lo0") or "loopback" in lowered:
                    continue
                total += int(stats.bytes_recv) + int(stats.bytes_sent)
            return total
    except Exception:
        pass

    try:
        if sys.platform.startswith("linux"):
            proc_path = Path("/proc/net/dev")
            if proc_path.is_file():
                return _parse_proc_net_dev(proc_path.read_text(encoding="utf-8", errors="ignore"))
            return None

        if sys.platform == "darwin":
            out = _run_cmd(["netstat", "-ibn"]) or _run_cmd(["netstat", "-ib"])
            if out:
                return _parse_macos_netstat_ib(out)
            return None

        if sys.platform == "win32" or os.name == "nt":
            ps_cmd = (
                "$s = Get-NetAdapterStatistics -ErrorAction SilentlyContinue "
                "| Where-Object { $_.Name -notlike '*Loopback*' }; "
                "($s | Measure-Object -Property ReceivedBytes -Sum).Sum + "
                "($s | Measure-Object -Property SentBytes -Sum).Sum"
            )
            out = _run_cmd(["powershell", "-NoProfile", "-Command", ps_cmd], timeout=6.0)
            if out:
                return _parse_windows_net_stats(out)
            return None
    except Exception:
        return None
    return None


def measure_current_throughput_mbps(sample_seconds: float = 1.5) -> float:
    """Measure current local network throughput (RX + TX) in Mbps."""
    if sample_seconds <= 0:
        return 0.0
    try:
        start_bytes = _read_total_network_bytes()
        if start_bytes is None:
            return 0.0
        t0 = time.monotonic()
        time.sleep(sample_seconds)
        end_bytes = _read_total_network_bytes()
        t1 = time.monotonic()
        if end_bytes is None:
            return 0.0
        elapsed = max(t1 - t0, 1e-6)
        delta_bytes = max(0, end_bytes - start_bytes)
        mbps = (delta_bytes * 8.0) / (elapsed * 1_000_000.0)
        return round(mbps, 4)
    except Exception:
        return 0.0


def is_network_busy(threshold_mbps: float = 5.0, sample_seconds: float = 1.5) -> tuple[bool, float]:
    """Return ``(is_busy, measured_mbps)`` using a short byte-counter sample."""
    measured = measure_current_throughput_mbps(sample_seconds=sample_seconds)
    return (measured >= threshold_mbps, round(measured, 2))

"""Unit tests for netupgrader.network and netupgrader.speedtest_runner."""

from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from netupgrader.config import Config
from netupgrader import network
from netupgrader.speedtest_runner import SpeedTestResult, run_speedtest


class _FakeStreamResponse:
    def __init__(self, data: bytes, headers: dict[str, str] | None = None) -> None:
        self._data = data
        self._pos = 0
        self.headers = headers or {}

    def read(self, size: int = -1) -> bytes:
        if size == -1:
            out = self._data[self._pos :]
            self._pos = len(self._data)
            return out
        out = self._data[self._pos : self._pos + size]
        self._pos += len(out)
        return out

    def __enter__(self) -> "_FakeStreamResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


class TestNetworkDetection(unittest.TestCase):
    def test_macos_wifi_and_wired_parsing(self) -> None:
        route_out = "   route to: default\n  interface: en0\n"
        ports_wifi = (
            "Hardware Port: Wi-Fi\n"
            "Device: en0\n"
            "Ethernet Address: aa:bb:cc:dd:ee:ff\n"
        )
        ports_wired = (
            "Hardware Port: Thunderbolt Ethernet\n"
            "Device: en0\n"
            "Ethernet Address: aa:bb:cc:dd:ee:ff\n"
        )

        with mock.patch.object(network.sys, "platform", "darwin"):
            with mock.patch.object(network, "_run_cmd", side_effect=[route_out, ports_wifi]):
                self.assertEqual(network.detect_connection_type(), "wifi")
            with mock.patch.object(network, "_run_cmd", side_effect=[route_out, ports_wired]):
                self.assertEqual(network.detect_connection_type(), "wired")

    def test_linux_wifi_and_wired_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sys_net = Path(tmp)
            (sys_net / "wlan0" / "wireless").mkdir(parents=True)
            (sys_net / "enp3s0").mkdir(parents=True)
            (sys_net / "enp3s0" / "type").write_text("1\n", encoding="utf-8")

            with mock.patch.object(
                network,
                "_run_cmd",
                return_value="1.1.1.1 via 192.168.1.1 dev wlan0 src 192.168.1.10",
            ):
                self.assertEqual(network._detect_linux_connection_type(sys_net), "wifi")

            with mock.patch.object(
                network,
                "_run_cmd",
                return_value="1.1.1.1 via 192.168.1.1 dev enp3s0 src 192.168.1.10",
            ):
                self.assertEqual(network._detect_linux_connection_type(sys_net), "wired")

    def test_windows_connection_detection(self) -> None:
        wifi_json = '{"Name":"Wi-Fi","InterfaceDescription":"Intel Wi-Fi 6E","MediaType":"802.3","PhysicalMediaType":"Native 802.11"}'
        wired_json = '{"Name":"Ethernet","InterfaceDescription":"Realtek PCIe GbE","MediaType":"802.3","PhysicalMediaType":"802.3"}'

        with mock.patch.object(network.sys, "platform", "win32"):
            with mock.patch.object(network, "_run_cmd", return_value=wifi_json):
                self.assertEqual(network.detect_connection_type(), "wifi")
            with mock.patch.object(network, "_run_cmd", return_value=wired_json):
                self.assertEqual(network.detect_connection_type(), "wired")
            vpn_json = '{"Name":"wg0","InterfaceDescription":"WireGuard Tunnel","MediaType":"802.3","PhysicalMediaType":"Unspecified"}'
            with mock.patch.object(network, "_run_cmd", return_value=vpn_json):
                self.assertEqual(network.detect_connection_type(), "vpn")

    def test_vpn_detection_macos_and_linux(self) -> None:
        with mock.patch.object(network.sys, "platform", "darwin"):
            with mock.patch.object(network, "_run_cmd", return_value="   route to: default\n  interface: utun4\n"):
                self.assertEqual(network.detect_connection_type(), "vpn")
        # Ensure "Thunderbolt Ethernet" does NOT false-match "tun"
        self.assertEqual(network._classify_label("Thunderbolt Ethernet"), "wired")

        with tempfile.TemporaryDirectory() as tmp:
            sys_net = Path(tmp)
            (sys_net / "wg0").mkdir(parents=True)
            with mock.patch.object(
                network,
                "_run_cmd",
                return_value="1.1.1.1 via 10.0.0.1 dev wg0 src 10.0.0.2",
            ):
                self.assertEqual(network._detect_linux_connection_type(sys_net), "vpn")

    def test_detect_connection_type_never_crashes(self) -> None:
        with mock.patch.object(network.sys, "platform", "darwin"):
            with mock.patch.object(network, "_detect_macos_connection_type", side_effect=RuntimeError("boom")):
                self.assertEqual(network.detect_connection_type(), "unknown")

    def test_macos_netstat_parser_handles_missing_address_and_loopback(self) -> None:
        sample = "\n".join(
            [
                "Name       Mtu   Network       Address            Ipkts Ierrs     Ibytes    Opkts Oerrs     Obytes  Coll",
                "lo0        16384 <Link#1>                        248343     0 1523200676   248343     0 1523200676     0",
                "en0        1500  <Link#5>    d2:90:7f:88:a4:ce  2103098     0       1000   461588     0       2000     0",
                "en0        1500  192.168.1     192.168.1.187    2103098     -       1000   461588     -       2000     0",
                "utun0      1500  <Link#8>                             0     0        300        1     0        400     0",
            ]
        )
        # Should ignore lo0 and duplicate IPv4 en0 row: 1000 + 2000 + 300 + 400 = 3700
        self.assertEqual(network._parse_macos_netstat_ib(sample), 3700)

    def test_linux_proc_net_dev_parser(self) -> None:
        sample = "\n".join(
            [
                "Inter-|   Receive                                                |  Transmit",
                " face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed",
                "    lo:  999999    100    0    0    0     0          0         0   999999    100    0    0    0     0       0          0",
                "  eth0:    1500     10    0    0    0     0          0         0     2500     12    0    0    0     0       0          0",
            ]
        )
        self.assertEqual(network._parse_proc_net_dev(sample), 4000)

    def test_throughput_and_busy_check(self) -> None:
        # 2,000,000 bytes in 1.0 second = 16.0 Mbps
        with (
            mock.patch.object(network, "_read_total_network_bytes", side_effect=[1_000_000, 3_000_000]),
            mock.patch.object(network.time, "monotonic", side_effect=[100.0, 101.0]),
            mock.patch.object(network.time, "sleep"),
        ):
            busy, mbps = network.is_network_busy(threshold_mbps=5.0, sample_seconds=1.0)
        self.assertTrue(busy)
        self.assertEqual(mbps, 16.0)

        # 100,000 bytes in 1.0 second = 0.8 Mbps -> not busy
        with (
            mock.patch.object(network, "_read_total_network_bytes", side_effect=[500_000, 600_000]),
            mock.patch.object(network.time, "monotonic", side_effect=[200.0, 201.0]),
            mock.patch.object(network.time, "sleep"),
        ):
            busy, mbps = network.is_network_busy(threshold_mbps=5.0, sample_seconds=1.0)
        self.assertFalse(busy)
        self.assertEqual(mbps, 0.8)


class TestSpeedTestRunner(unittest.TestCase):
    def test_result_roundtrip_from_csv_strings(self) -> None:
        raw = {
            "timestamp": "2026-11-28T01:00:00Z",
            "download_mbps": "145.67",
            "upload_mbps": "22.1",
            "ping_ms": "11.5",
            "server_name": "Cloudflare (ORD)",
            "connection_type": "wired",
            "skipped": "False",
            "skip_reason": "",
            "busy_mbps": "0.42",
            "engine": "cloudflare",
        }
        res = SpeedTestResult.from_dict(raw)
        self.assertEqual(res.download_mbps, 145.67)
        self.assertFalse(res.skipped)
        self.assertEqual(res.to_dict()["engine"], "cloudflare")

    def test_run_speedtest_skips_when_network_busy(self) -> None:
        cfg = Config(busy_threshold_mbps=4.0)
        with (
            mock.patch("netupgrader.speedtest_runner.detect_connection_type", return_value="wired"),
            mock.patch("netupgrader.speedtest_runner.is_network_busy", return_value=(True, 12.34)) as mock_busy,
        ):
            res = run_speedtest(config=cfg, check_busy=True)

        mock_busy.assert_called_once_with(threshold_mbps=4.0)
        self.assertTrue(res.skipped)
        self.assertEqual(res.skip_reason, "network_busy")
        self.assertEqual(res.busy_mbps, 12.34)
        self.assertEqual(res.download_mbps, 0.0)
        self.assertEqual(res.upload_mbps, 0.0)
        self.assertEqual(res.ping_ms, 0.0)
        self.assertEqual(res.connection_type, "wired")
        self.assertTrue(res.timestamp.endswith("Z"))

    def test_run_speedtest_uses_speedtest_lib_when_available(self) -> None:
        fake_mod = types.ModuleType("speedtest")

        class _FakeSpeedtest:
            def __init__(self, secure: bool = True) -> None:
                self.results = types.SimpleNamespace(ping=12.4)

            def get_best_server(self) -> dict[str, object]:
                return {"sponsor": "Example ISP", "name": "Denver", "country": "US", "latency": 12.4}

            def download(self) -> float:
                return 250_000_000.0  # 250 Mbps

            def upload(self) -> float:
                return 40_000_000.0  # 40 Mbps

        fake_mod.Speedtest = _FakeSpeedtest  # type: ignore[attr-defined]

        with (
            mock.patch.dict(sys.modules, {"speedtest": fake_mod}),
            mock.patch("netupgrader.speedtest_runner.detect_connection_type", return_value="wired"),
            mock.patch("netupgrader.speedtest_runner.is_network_busy", return_value=(False, 0.3)),
        ):
            res = run_speedtest(check_busy=True, preferred_engine="auto")

        self.assertFalse(res.skipped)
        self.assertEqual(res.download_mbps, 250.0)
        self.assertEqual(res.upload_mbps, 40.0)
        self.assertEqual(res.ping_ms, 12.4)
        self.assertEqual(res.server_name, "Example ISP, Denver, US")
        self.assertEqual(res.engine, "speedtest-cli")
        self.assertEqual(res.busy_mbps, 0.3)

    def test_run_speedtest_falls_back_to_cloudflare_pure_python(self) -> None:
        # Simulate speedtest library failure -> automatic Cloudflare fallback
        def fake_urlopen(req: object, timeout: float = 20.0) -> _FakeStreamResponse:
            url = getattr(req, "full_url", "")
            headers = {"cf-ray": "8a1b2c3d-ORD"}
            if "bytes=0" in url:
                return _FakeStreamResponse(b"", headers=headers)
            if "__down" in url:
                return _FakeStreamResponse(b"x" * 1_000_000, headers=headers)
            return _FakeStreamResponse(b"ok", headers=headers)

        # Provide monotonic perf_counter timestamps:
        # 3 pings (0.01s, 0.02s, 0.03s -> median 20ms), download (0.1s -> 80 Mbps), upload (0.4s for 5MB -> 100 Mbps)
        times = [
            10.00, 10.01,
            10.10, 10.12,
            10.20, 10.23,
            11.00, 11.10,
            12.00, 12.40,
        ]
        with (
            mock.patch("netupgrader.speedtest_runner._run_speedtest_lib", side_effect=ImportError("no module")),
            mock.patch("netupgrader.speedtest_runner.detect_connection_type", return_value="wifi"),
            mock.patch("netupgrader.speedtest_runner.is_network_busy", return_value=(False, 0.1)),
            mock.patch("urllib.request.urlopen", side_effect=fake_urlopen),
            mock.patch("netupgrader.speedtest_runner.time.perf_counter", side_effect=times),
        ):
            res = run_speedtest(check_busy=True, preferred_engine="auto")

        self.assertFalse(res.skipped)
        self.assertEqual(res.engine, "cloudflare")
        self.assertEqual(res.server_name, "Cloudflare (ORD)")
        self.assertEqual(res.connection_type, "wifi")
        self.assertAlmostEqual(res.ping_ms, 20.0, places=1)
        self.assertAlmostEqual(res.jitter_ms, 10.0, places=1)
        self.assertAlmostEqual(res.download_mbps, 80.0, places=1)
        self.assertAlmostEqual(res.upload_mbps, 100.0, places=1)

    def test_run_speedtest_skips_when_vpn_active_and_runs_when_forced(self) -> None:
        cfg = Config(skip_on_vpn=True)
        with (
            mock.patch("netupgrader.speedtest_runner.detect_connection_type", return_value="vpn"),
            mock.patch("netupgrader.speedtest_runner.is_network_busy") as mock_busy,
        ):
            res = run_speedtest(config=cfg, check_busy=True)
        mock_busy.assert_not_called()
        self.assertTrue(res.skipped)
        self.assertEqual(res.skip_reason, "vpn_active")
        self.assertEqual(res.connection_type, "vpn")

        with (
            mock.patch("netupgrader.speedtest_runner.detect_connection_type", return_value="vpn"),
            mock.patch(
                "netupgrader.speedtest_runner._run_cloudflare_speedtest",
                return_value=(310.0, 45.0, 12.0, 1.5, "Cloudflare (ORD)", "cloudflare"),
            ),
        ):
            forced = run_speedtest(config=cfg, check_busy=False, preferred_engine="cloudflare")
        self.assertFalse(forced.skipped)
        self.assertEqual(forced.download_mbps, 310.0)
        self.assertEqual(forced.jitter_ms, 1.5)

    def test_cloudflare_adaptive_burst_for_high_speed_lines(self) -> None:
        from netupgrader.speedtest_runner import _run_cloudflare_speedtest

        def fake_urlopen(req: object, timeout: float = 20.0) -> _FakeStreamResponse:
            url = getattr(req, "full_url", "")
            headers = {"cf-ray": "8a1b2c3d-ORD"}
            if "bytes=0" in url:
                return _FakeStreamResponse(b"", headers=headers)
            if "bytes=15000000" in url:
                return _FakeStreamResponse(b"x" * 15_000_000, headers=headers)
            if "__down" in url:
                return _FakeStreamResponse(b"x" * 10_000_000, headers=headers)
            return _FakeStreamResponse(b"ok", headers=headers)

        # 3 pings (10ms, 15ms, 11ms -> median 11ms, jitter mean(|5|,|-4|)=4.5ms)
        # initial DL 10MB in 0.2s (400 Mbps -> triggers 3x15MB burst in 0.4s -> 900 Mbps)
        # initial UL 5MB in 0.1s (400 Mbps -> triggers 2x8MB burst in 0.2s -> 640 Mbps)
        times = [
            1.000, 1.010,
            1.100, 1.115,
            1.200, 1.211,
            2.000, 2.200,
            2.300, 2.700,
            3.000, 3.100,
            3.200, 3.400,
        ]
        with (
            mock.patch("urllib.request.urlopen", side_effect=fake_urlopen),
            mock.patch("netupgrader.speedtest_runner.time.perf_counter", side_effect=times),
        ):
            dl, ul, ping, jitter, server, engine = _run_cloudflare_speedtest(adaptive=True)

        self.assertEqual(engine, "cloudflare")
        self.assertEqual(server, "Cloudflare (ORD)")
        self.assertAlmostEqual(ping, 11.0, places=1)
        self.assertAlmostEqual(jitter, 4.5, places=1)
        self.assertAlmostEqual(dl, 900.0, places=1)
        self.assertAlmostEqual(ul, 640.0, places=1)


if __name__ == "__main__":
    unittest.main()

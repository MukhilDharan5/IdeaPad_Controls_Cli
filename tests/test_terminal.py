from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from ideapad_control_center.hardware import controls
from ideapad_control_center.hardware.sysfs import Sysfs
from ideapad_control_center.helper.gamezone import GameZoneFirmware
from ideapad_control_center.helper.writer import ValidatedWriter
from ideapad_control_center.telemetry import TelemetrySample, sample
from ideapad_control_center.terminal import Backend, Dashboard, screen


class TelemetryTests(TestCase):
    def test_switch_persists_and_rejects_inflight_result(self):
        with TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=1) as pool:
            path = Path(tmp) / "telemetry"
            now = Mock(return_value=1)
            backend = Mock()
            dashboard = Dashboard(backend, path, now)
            with patch("ideapad_control_center.terminal.sample", return_value=TelemetrySample(["old"])) as sampler:
                dashboard.tick(pool)
                dashboard.pending[1].result()
                dashboard.toggle_telemetry()
                dashboard.tick(pool)
                self.assertFalse(Dashboard(backend, path).enabled)
                self.assertEqual(dashboard.readings, [])
                self.assertEqual(sampler.call_count, 1)
                dashboard.toggle_telemetry()
                dashboard.tick(pool)
                self.assertIsNone(dashboard.pending)
                now.return_value = 6
                dashboard.tick(pool)
                dashboard.pending[1].result()
                sampler.assert_called_with(backend.fs, False)

    def test_battery_opt_in_and_gpu_uses_cached_state(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            attributes = {
                "bus/pci/devices/card/class": "0x030000",
                "bus/pci/devices/card/vendor": "0x10de",
                "bus/pci/devices/card/power/runtime_status": "suspended",
                "bus/pci/devices/card/power_state": "D3cold",
                "class/power_supply/BAT/type": "Battery",
                "class/power_supply/BAT/status": "Discharging",
                "class/power_supply/BAT/power_now": "10000000",
                "class/power_supply/BAT/energy_full": "40000000",
                "class/power_supply/BAT/energy_now": "20000000",
            }
            for name, value in attributes.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(value)
            fs = Sysfs(root)
            with patch.object(fs, "read", wraps=fs.read) as read:
                reading = sample(fs, False, lambda: None)
                self.assertIn("  PCI power state: D3cold  |  Runtime: suspended", reading.lines)
                self.assertIn("  P-state / GPU draw: GPU suspended", reading.lines)
                self.assertFalse(any("power_now" in args.args[0] or "/hwmon/" in args.args[0]
                                     for args in read.call_args_list))
                calls = [args.args[0] for args in read.call_args_list]
                self.assertLess(calls.index("bus/pci/devices/card/power/runtime_status"),
                                calls.index("bus/pci/devices/card/power_state"))
            (root / "bus/pci/devices/card/power/runtime_status").write_text("active")
            (root / "bus/pci/devices/card/power_state").write_text("D0")
            with patch.object(fs, "read", wraps=fs.read) as read:
                reading = sample(fs, True, lambda: None)
                self.assertIn("  PCI power state: D0  |  Runtime: active", reading.lines)
                self.assertIn("  P-state / GPU draw: No passive driver reading", reading.lines)
                self.assertIn("Time left: 2h 00m (estimated from power)", reading.lines)
                self.assertEqual(reading.battery_power, "10.0 W (discharging)")
                self.assertEqual(sum(args.args[0].endswith("/power_now") for args in read.call_args_list), 1)
                self.assertFalse(any("/hwmon/" in args.args[0] for args in read.call_args_list))

    def test_tracking_status_shows_sample_and_clears_on_disable(self):
        with TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=1) as pool:
            now = Mock(return_value=1)
            dashboard = Dashboard(Mock(), Path(tmp) / "telemetry", now)
            dashboard.toggle_tracking()
            self.assertEqual(dashboard.tracking_status(), "Waiting for sample")
            reading = TelemetrySample(["Time left: 2h 00m (estimated from power)"], "10.0 W (discharging)")
            with patch("ideapad_control_center.terminal.sample", return_value=reading):
                dashboard.tick(pool)
                dashboard.pending[1].result()
                dashboard.tick(pool)
            self.assertEqual(dashboard.tracking_status(), "10.0 W (discharging)")
            dashboard.toggle_tracking()
            self.assertEqual(dashboard.tracking_status(), "Off")
            self.assertEqual(dashboard.readings, [])


class ProfileTests(TestCase):
    gamezone = "class/platform-profile/platform-profile-7"
    aggregate = "firmware/acpi/platform_profile"

    def setUp(self):
        self.backend = Backend()
        self.backend.fs = Sysfs(self.enterContext(TemporaryDirectory()))
        self.backend.power = Mock()
        self.backend.power.read.return_value = {
            "available": True, "active": "power-saver", "profiles": ["power-saver", "performance"],
        }
        self.put("class/dmi/id/sys_vendor", "LENOVO")
        self.put("class/dmi/id/product_name", "82K2")

    def put(self, relative, value):
        path = self.backend.fs.path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)

    def add_gamezone(self):
        self.put(self.gamezone + "/name", "lenovo-wmi-gamezone")
        self.put(self.gamezone + "/profile", "balanced")
        self.put(self.gamezone + "/choices", "low-power balanced performance custom")

    def test_power_rows_use_separate_sources_and_setters(self):
        self.add_gamezone()
        self.put(self.aggregate, "performance")
        self.put(self.aggregate + "_choices", "low-power balanced performance")
        self.backend.control_bus = Mock()
        with (patch.object(controls, "helper_available", return_value=True),
              patch.object(controls, "read_firmware_mode", side_effect=RuntimeError("Old helper"))):
            (daemon, gamezone, *_), _ = self.backend.state()
        self.assertEqual(daemon[:3], ("Power Profiles Daemon", "Power Saver",
                                     [("Power Saver", "power-saver"), ("Performance", "performance")]))
        self.assertEqual(gamezone[:3], ("Lenovo GameZone power mode (driver)", "Balanced",
                                       [("Quiet", "low-power"), ("Balanced", "balanced"),
                                        ("Performance", "performance"), ("Custom", "custom")]))
        with patch.object(controls, "set_control") as set_control:
            daemon[3]("performance")
            set_control.assert_not_called()
            gamezone[3]("low-power")
            set_control.assert_called_once_with("gamezone-mode", "low-power", bus=self.backend.control_bus)
        self.backend.power.set_profile.assert_called_once_with("performance")

    def test_direct_firmware_reading_and_control_take_precedence_over_driver(self):
        self.add_gamezone()
        self.backend.control_bus = Mock()
        with (patch.object(controls, "helper_available", return_value=True),
              patch.object(controls, "read_firmware_mode", return_value="performance") as read_mode,
              patch.object(controls, "set_firmware_mode") as set_mode,
              patch.object(controls, "set_control") as set_control):
            (daemon, gamezone, *_), _ = self.backend.state()
            self.assertEqual(daemon[1], "Power Saver")
            self.assertEqual(gamezone[:3], ("Lenovo GameZone power mode (firmware)", "Extreme Performance",
                                            [("Battery Saving", "low-power"), ("Intelligent Cooling", "balanced"),
                                             ("Extreme Performance", "performance")]))
            gamezone[3]("low-power")
        read_mode.assert_called_once_with(bus=self.backend.control_bus)
        set_mode.assert_called_once_with("low-power", bus=self.backend.control_bus)
        set_control.assert_not_called()
        self.backend.power.set_profile.assert_not_called()

    def test_daemon_is_usable_without_a_gamezone_driver_or_helper(self):
        self.put(self.aggregate, "balanced")
        self.put(self.aggregate + "_choices", "low-power balanced performance")
        self.put(self.gamezone + "/name", "another-driver")
        self.put(self.gamezone + "/profile", "balanced")
        self.put(self.gamezone + "/choices", "low-power balanced performance")
        (daemon, gamezone, *_), _ = self.backend.state()
        self.assertEqual(daemon[1], "Power Saver")
        self.assertTrue(daemon[2])
        self.assertEqual(gamezone[1:3], (None, []))

    def test_gamezone_remains_readable_without_daemon_or_helper(self):
        self.add_gamezone()
        self.backend.power.read.return_value = {"available": False}
        (daemon, gamezone, *_), _ = self.backend.state()
        self.assertEqual(daemon[1:3], (None, []))
        self.assertEqual(gamezone[1:3], ("Balanced", []))

    def test_helper_changes_only_gamezone_with_a_managed_platform_profile(self):
        self.add_gamezone()
        self.put(self.aggregate, "performance")
        self.put(self.aggregate + "_choices", "low-power balanced performance")
        fs = self.backend.fs
        writer = ValidatedWriter(fs, profile_managed=lambda: True)
        self.assertEqual(writer.set("test", "gamezone-mode", "low-power"), "balanced")
        self.assertEqual(fs.read(self.gamezone + "/profile"), "low-power")
        self.assertEqual(fs.read(self.aggregate), "performance")
        with self.assertRaisesRegex(ValueError, "direct writes would conflict"):
            writer.set("test", "platform-profile", "balanced")
        with self.assertRaisesRegex(ValueError, "Unsupported interface or value"):
            writer.set("test", "gamezone-mode", "power-saver")

    def test_gamezone_write_requires_readback(self):
        self.add_gamezone()
        writer = ValidatedWriter(self.backend.fs)
        with patch.object(writer, "write_attribute"), self.assertRaisesRegex(OSError, "did not confirm"):
            writer.set("test", "gamezone-mode", "low-power")


class FirmwareModeTests(TestCase):
    gz44 = rb"\_SB.PCI0.LPC0.EC0.GZ44"
    spmo = rb"\_SB.PCI0.LPC0.EC0.SPMO"

    def setUp(self):
        self.fs = Mock(spec=Sysfs)
        self.fs.read.side_effect = {
            "class/dmi/id/sys_vendor": "LENOVO", "class/dmi/id/product_name": "82K2",
        }.get
        self.gamezone = GameZoneFirmware(self.fs)

    def test_spmo_is_used_when_gz44_is_missing(self):
        with patch.object(self.gamezone, "_evaluate",
                          side_effect=[b"Error: AE_NOT_FOUND", b"0x0", b"0x1", b"0x2"]) as evaluate:
            self.assertEqual(self.gamezone.read(), "balanced")
            self.assertEqual(self.gamezone.read(), "performance")
            self.assertEqual(self.gamezone.read(), "low-power")
        self.assertEqual([call.args[0] for call in evaluate.call_args_list],
                         [self.gz44, self.spmo, self.spmo, self.spmo])

    def test_firmware_uses_distinct_write_values_and_waits_for_readback(self):
        for token, value, reply in (("low-power", b"1", b"0x2"), ("balanced", b"2", b"0x0"),
                                    ("performance", b"3", b"0x1")):
            initial = b"0x1" if reply == b"0x0" else b"0x0"
            with (self.subTest(mode=token),
                  patch.object(self.gamezone, "_evaluate",
                               side_effect=[initial, b"0x0", initial, reply]) as evaluate,
                  patch("ideapad_control_center.helper.gamezone.time.sleep")):
                self.assertEqual(self.gamezone.set(token), token)
                command = rb"\_SB_.GZFD.WMAA 0 0x2C " + value
                self.assertEqual([call.args[0] for call in evaluate.call_args_list],
                                 [self.gz44, command, self.gz44, self.gz44])

    def test_unconfirmed_firmware_set_is_an_error(self):
        with (patch.object(self.gamezone, "_evaluate", return_value=b"0x0"),
              patch("ideapad_control_center.helper.gamezone.time.sleep"),
              self.assertRaisesRegex(ValueError, "did not confirm")):
            self.gamezone.set("performance")

    def test_unknown_firmware_reading_cannot_confirm_mode(self):
        with patch.object(self.gamezone, "_evaluate", return_value=b"0x3") as evaluate:
            with self.assertRaisesRegex(ValueError, "unavailable"):
                self.gamezone.set("balanced")
            evaluate.assert_called_once_with(self.gz44)

    def test_proc_reply_strips_kernel_nul(self):
        with (patch("ideapad_control_center.helper.gamezone.os.open", return_value=7),
              patch("ideapad_control_center.helper.gamezone.os.write", return_value=len(self.gz44)) as write,
              patch("ideapad_control_center.helper.gamezone.os.read", return_value=b"0x2"+b"\0") as read,
              patch("ideapad_control_center.helper.gamezone.os.close") as close):
            self.assertEqual(self.gamezone.read(), "low-power")
        write.assert_called_once_with(7, self.gz44)
        read.assert_called_once_with(7, 4096)
        close.assert_called_once_with(7)

    def test_other_models_never_call_acpi(self):
        self.fs.read.side_effect = {"class/dmi/id/sys_vendor": "LENOVO",
                                    "class/dmi/id/product_name": "82K6"}.get
        with patch.object(self.gamezone, "_evaluate") as evaluate:
            self.assertEqual(self.gamezone.read(), "")
            with self.assertRaisesRegex(ValueError, "unavailable"):
                self.gamezone.set("balanced")
            evaluate.assert_not_called()


class SessionTests(TestCase):
    def test_screen_uses_default_colors_and_requests_access_once(self):
        window = Mock()
        window.getmaxyx.return_value = (24, 80)
        backend = Mock()
        backend.state.return_value = ([], "")
        dashboard = Mock(enabled=False, tracking=False)
        prompted = Event()
        backend.unlock.side_effect = prompted.set

        def quit_after_prompt():
            self.assertTrue(prompted.wait(timeout=2))
            return ord("q")

        window.getch.side_effect = quit_after_prompt
        with patch("ideapad_control_center.terminal.curses.use_default_colors") as default_colors:
            screen(window, backend, dashboard)
        default_colors.assert_called_once_with()
        self.assertTrue(all(len(draw.args) == 4 for draw in window.addnstr.call_args_list))
        backend.connect_controls.assert_called_once_with()
        backend.unlock.assert_called_once_with()
        backend.close_controls.assert_called_once_with()

    def test_unlock_write_and_close_share_one_helper_connection(self):
        backend = Backend()
        connection = Mock()
        with patch.multiple(controls,
                            open_control_session=Mock(return_value=connection),
                            helper_available=Mock(return_value=True),
                            unlock_controls=Mock(return_value=True),
                            set_control=Mock(), disconnect_controls=Mock()):
            backend.connect_controls()
            backend.unlock()
            backend.set_gamezone_mode("low-power")
            backend.close_controls()
            controls.unlock_controls.assert_called_once_with(bus=connection)
            controls.set_control.assert_called_once_with("gamezone-mode", "low-power", bus=connection)
            controls.disconnect_controls.assert_called_once_with(bus=connection)

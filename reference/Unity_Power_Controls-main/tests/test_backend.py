from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from ideapad_control_center.automation import Automation, Rules
from ideapad_control_center.diagnostics import report
from ideapad_control_center.hardware.discovery import discover
from ideapad_control_center.hardware.model import Metric
from ideapad_control_center.hardware.monitor import Reader
from ideapad_control_center.hardware.sysfs import Sysfs
from ideapad_control_center.helper.writer import ValidatedWriter
from ideapad_control_center.integrations.display import mutter_configuration, parse_kscreen, parse_mutter
from unittest.mock import patch


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fs = Sysfs(self.root)
        self.put("class/dmi/id/sys_vendor", "LENOVO")
        self.put("class/dmi/id/product_name", "82K2")
        self.put("class/dmi/id/product_version", "IdeaPad Gaming 3 15ACH6")
        self.put("firmware/acpi/platform_profile", "balanced")
        self.put("firmware/acpi/platform_profile_choices", "low-power balanced performance")
        self.put("devices/system/cpu/cpufreq/boost", "1")
        self.put("bus/platform/drivers/ideapad_acpi/VPC2004:00/conservation_mode", "0")
        self.put("bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock", "0")

    def put(self, path, value):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(str(value) + "\n")
        return file

    def reader(self):
        return Reader(discover(self.fs), self.fs)

    def battery(self):
        for key, value in dict(type="Battery", present="1", capacity="75", status="Discharging",
                               energy_full="30000000", energy_full_design="45000000", power_now="4500000", cycle_count="20").items():
            self.put("class/power_supply/BAT1/" + key, value)
        self.put("class/power_supply/AC/type", "Mains")
        self.put("class/power_supply/AC/online", "0")


class DiscoveryTests(Fixture):
    def test_verified_model(self):
        hardware = discover(self.fs)
        self.assertTrue(hardware.supported_model)
        self.assertTrue(hardware.capabilities["conservation"].available)
        self.assertTrue(hardware.capabilities["fn-lock"].available)
        self.assertFalse(hardware.capabilities["fan-control"].available)

    def test_similar_model_is_not_authorized(self):
        self.put("class/dmi/id/product_name", "82K1")
        self.assertFalse(discover(self.fs).capabilities["conservation"].available)
        self.assertFalse(discover(self.fs).capabilities["fn-lock"].available)

    def test_missing_interfaces_are_unavailable(self):
        empty = Sysfs(self.root / "missing")
        self.assertFalse(discover(empty).capabilities["cpu-boost"].available)
        self.assertFalse(discover(empty).capabilities["fn-lock"].available)

    def test_fn_lock_requires_readable_binary_state(self):
        for value in ("", "2", "unavailable", "0\n1"):
            with self.subTest(value=value):
                self.put("bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock", value)
                self.assertFalse(discover(self.fs).capabilities["fn-lock"].available)

    def test_current_must_match_platform_choices(self):
        self.put("firmware/acpi/platform_profile", "custom")
        self.assertFalse(discover(self.fs).capabilities["platform-profile"].available)

    def test_charging_requires_ideapad_extension(self):
        self.battery()
        self.put("class/power_supply/BAT1/charge_types", "Fast [Standard] Long_Life")
        self.assertFalse(discover(self.fs).capabilities["charge-type"].available)
        (self.root / "class/power_supply/BAT1/extensions/ideapad_laptop").mkdir(parents=True)
        hw = discover(self.fs)
        self.assertTrue(hw.capabilities["charge-type"].available)
        self.assertTrue(hw.capabilities["rapid-charge"].available)


class MonitoringTests(Fixture):
    def test_fn_lock_refreshes_after_keyboard_or_app_change(self):
        reader = self.reader()
        self.assertEqual(reader.read(set()).controls["fn-lock"], "0")
        self.put("bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock", "1")
        self.assertEqual(reader.read(set(), force_controls=True).controls["fn-lock"], "1")
        self.put("bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock", "0")
        reader.control_read_at = 0
        self.assertEqual(reader.read(set()).controls["fn-lock"], "0")

    def test_battery_units_and_calculated_health(self):
        self.battery()
        sample = self.reader().read({"battery"})
        self.assertEqual(sample.get("battery-power").value, 4.5)
        self.assertAlmostEqual(sample.get("battery-health").value, 100 * 30 / 45)
        self.assertTrue(sample.get("battery-health").calculated)
        self.assertFalse(sample.get("battery-power").calculated)

    def test_battery_current_voltage_fallback(self):
        self.battery()
        (self.root / "class/power_supply/BAT1/power_now").unlink()
        self.put("class/power_supply/BAT1/current_now", "1000000")
        self.put("class/power_supply/BAT1/voltage_now", "12000000")
        for category in ("battery", "battery-power"):
            with self.subTest(category=category):
                sample = self.reader().read({category})
                self.assertEqual(sample.get("battery-power").value, 12)
                self.assertTrue(sample.get("battery-power").calculated)

    def test_basic_battery_power_skips_hidden_readings(self):
        self.battery()
        reader = self.reader()
        with patch.object(reader.fs, "read", wraps=reader.fs.read) as reads:
            sample = reader.read({"battery-power"})
        self.assertEqual(set(sample.metrics), {"battery-power", "battery-status"})
        self.assertEqual(sample.get("battery-power").value, 4.5)
        self.assertEqual(sample.get("battery-status").value, "Discharging")
        hidden = {"capacity", "cycle_count", "energy_full", "energy_full_design", "charge_full", "charge_full_design"}
        self.assertFalse(any(Path(invocation.args[0]).name in hidden for invocation in reads.call_args_list))

    def test_basic_battery_power_handles_missing_battery(self):
        self.assertIsNone(self.reader().read({"battery-power"}).get("battery-power").value)

    def test_zero_design_capacity(self):
        self.battery()
        self.put("class/power_supply/BAT1/energy_full_design", "0")
        self.assertIsNone(self.reader().read({"battery"}).get("battery-health").value)

    def test_unknown_power_source_is_not_battery(self):
        self.assertIsNone(self.reader().read({"battery"}).get("ac-online").value)

    def test_power_source_monitoring_does_not_read_battery(self):
        self.battery()
        sample = self.reader().read({"power-source"})
        self.assertFalse(sample.get("ac-online").value)
        self.assertNotIn("battery-percent", sample.metrics)

    def test_categories_do_not_sample_disabled_sensors(self):
        self.battery()
        self.assertNotIn("battery-percent", self.reader().read({"cpu"}).metrics)

    def test_invalid_sensor_does_not_crash(self):
        self.battery()
        self.put("class/power_supply/BAT1/power_now", "invalid")
        self.assertIsNone(self.reader().read({"battery"}).get("battery-power").value)

    def test_suspended_nvidia_skips_telemetry(self):
        base = "bus/pci/devices/0000:01:00.0"
        for key, value in {"class": "0x030200", "vendor": "0x10de", "device": "0x25a5", "power/runtime_status": "suspended", "d3cold_allowed": "1", "hwmon/hwmon0/name": "nvidia", "hwmon/hwmon0/temp1_input": "95000"}.items():
            self.put(base + "/" + key, value)
        reader = self.reader()
        with patch.object(reader.fs, "read", wraps=reader.fs.read) as reads:
            sample = reader.read({"gpu"})
        self.assertFalse(any("/hwmon/" in invocation.args[0] for invocation in reads.call_args_list))
        self.assertEqual(sample.get("gpu-0-runtime").value, "suspended")
        self.assertIsNone(sample.get("gpu-0-temperature").value)
        self.assertIn("skipped", sample.get("gpu-0-temperature").reason)

    def test_gpu_power_is_never_cpu_power(self):
        self.put("class/hwmon/hwmon0/name", "amdgpu")
        self.put("class/hwmon/hwmon0/power1_input", "35000000")
        self.assertIsNone(self.reader().read({"cpu"}).get("cpu-power").value)

    def test_private_legion_sensors_are_not_used(self):
        self.put("class/hwmon/hwmon0/name", "legion_hwmon")
        self.put("class/hwmon/hwmon0/fan1_input", "4500")
        self.assertNotIn("fan-fan1", self.reader().read({"thermal"}).metrics)

    def test_metric_zero_is_valid(self):
        self.assertEqual(Metric(0, "W").text(), "0.0 W")

    def test_charging_mode_is_parsed_once(self):
        self.battery()
        self.put("class/power_supply/BAT1/charge_types", "Fast Standard [Long_Life]")
        (self.root / "class/power_supply/BAT1/extensions/ideapad_laptop").mkdir(parents=True)
        sample = self.reader().read({"battery"})
        self.assertEqual(sample.controls["charge-type"], "Long_Life")
        self.assertEqual(sample.controls["conservation"], "1")
        self.assertEqual(sample.controls["rapid-charge"], "0")

    def test_diagnostics_excludes_sensitive_identifiers(self):
        self.battery()
        self.put("class/power_supply/BAT1/serial_number", "SECRET-SERIAL")
        self.put("class/dmi/id/product_serial", "SECRET-PRODUCT")
        text = json.dumps(report(discover(self.fs), self.reader().read({"battery"})))
        self.assertNotIn("SECRET", text)


class WriterTests(Fixture):
    def setUp(self):
        super().setUp()
        self.writer = ValidatedWriter(self.fs, profile_managed=lambda: False)

    def test_validated_change_and_restore(self):
        self.writer.set(":1.1", "cpu-boost", "0")
        self.assertEqual(self.fs.read("devices/system/cpu/cpufreq/boost"), "0")
        self.writer.restore(":1.1", "cpu-boost")
        self.assertEqual(self.fs.read("devices/system/cpu/cpufreq/boost"), "1")

    def test_fn_lock_change_and_restore_with_power_service_active(self):
        self.writer.profile_managed = lambda: True
        self.assertEqual(self.writer.set("a", "fn-lock", "1"), "0")
        path = "bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock"
        self.assertEqual(self.fs.read(path), "1")
        with self.assertRaises(ValueError):
            self.writer.restore("b", "fn-lock")
        self.writer.set("a", "fn-lock", "0")
        self.writer.set("a", "fn-lock", "1")
        self.assertEqual(self.writer.restore("a", "fn-lock"), "0")
        self.assertEqual(self.fs.read(path), "0")

    def test_missing_fn_lock_rejects_write(self):
        (self.root / "bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock").unlink()
        with self.assertRaises(ValueError):
            self.writer.set("a", "fn-lock", "1")

    def test_preserves_first_original(self):
        self.writer.set("a", "cpu-boost", "0")
        self.writer.set("a", "cpu-boost", "1")
        self.writer.set("a", "cpu-boost", "0")
        self.assertEqual(self.writer.originals[("a", "cpu-boost")], "1")

    def test_other_connection_cannot_restore(self):
        self.writer.set("a", "cpu-boost", "0")
        with self.assertRaises(ValueError):
            self.writer.restore("b", "cpu-boost")

    def test_arbitrary_paths_and_values_rejected(self):
        for key, value in (("/proc/acpi/call", "1"), ("cpu-boost", "2"), ("cpu-boost", "1\n0"), ("fn-lock", "2"), ("fn-lock", "1\n0"), ("platform-profile", "extreme"), ("fan-mode", "4")):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                self.writer.set("a", key, value)

    def test_wrong_model_rejects_all_writes(self):
        self.put("class/dmi/id/product_name", "UNKNOWN")
        for key in ("cpu-boost", "fn-lock"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.writer.set("a", key, "0")

    def test_profile_conflict_rejected(self):
        self.writer.profile_managed = lambda: True
        with self.assertRaises(ValueError):
            self.writer.set("a", "platform-profile", "performance")

    def test_symlink_escape_rejected(self):
        with tempfile.TemporaryDirectory() as outside:
            for key, path in (("cpu-boost", "devices/system/cpu/cpufreq/boost"),
                              ("fn-lock", "bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock")):
                with self.subTest(key=key):
                    file = Path(outside) / key
                    file.write_text("1")
                    original = self.root / path
                    original.unlink()
                    original.symlink_to(file)
                    with self.assertRaises(ValueError):
                        self.writer.set("a", key, "0")
                    self.assertEqual(file.read_text(), "1")

    def test_unverified_rapid_attribute_does_not_authorize_conservation(self):
        self.put("bus/platform/drivers/ideapad_acpi/VPC2004:00/rapid_charge", "1")
        self.assertFalse(discover(self.fs).capabilities["rapid-charge"].available)
        with self.assertRaises(ValueError):
            self.writer.set("a", "conservation", "1")

    def test_owner_cleanup(self):
        self.writer.set("a", "cpu-boost", "0")
        self.writer.forget("a")
        self.assertFalse(self.writer.originals)

    def test_legacy_unknown_rapid_charge_is_rejected(self):
        with self.assertRaises(ValueError):
            self.writer.set("a", "conservation", "1")

    def test_failed_confirmation_rolls_back(self):
        for key, path, previous, requested in (("cpu-boost", "devices/system/cpu/cpufreq/boost", "1", "0"),
                ("fn-lock", "bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock", "0", "1")):
            with self.subTest(key=key):
                writes = []
                def write(attribute, value):
                    writes.append(value)
                    attribute.write_text("2" if len(writes) == 1 else value)
                with patch.object(self.writer, "write_attribute", side_effect=write):
                    with self.assertRaises(OSError):
                        self.writer.set("a", key, requested)
                self.assertEqual((self.root / path).read_text(), previous)
                self.assertEqual(writes, [requested, previous])

    def test_charging_mode_readback_and_restore(self):
        self.battery()
        self.put("class/power_supply/BAT1/charge_types", "Fast [Standard] Long_Life")
        (self.root / "class/power_supply/BAT1/extensions/ideapad_laptop").mkdir(parents=True)
        def kernel_write(attribute, value):
            attribute.write_text(" ".join(f"[{m}]" if m == value else m for m in ("Fast", "Standard", "Long_Life")))
        with patch.object(self.writer, "write_attribute", side_effect=kernel_write):
            self.writer.set("a", "charge-type", "Long_Life")
            self.assertEqual(self.writer.current(self.root / "class/power_supply/BAT1/charge_types", "charge-type"), "Long_Life")
            self.writer.restore("a", "charge-type")
        self.assertEqual(self.writer.current(self.root / "class/power_supply/BAT1/charge_types", "charge-type"), "Standard")


class AutomationTests(unittest.TestCase):
    def setUp(self):
        self.engine = Automation()
        self.state = dict(available=True, profiles=["power-saver", "balanced", "performance"], active="performance", holds=[], conflicts=[])
        self.rules = Rules(enabled=True)

    def test_no_startup_change_without_opt_in(self):
        self.assertEqual(self.engine.evaluate(False, self.rules, self.state), [])

    def test_edge_triggered_no_repeated_enforcement(self):
        self.engine.evaluate(True, self.rules, self.state)
        self.assertEqual(self.engine.evaluate(False, self.rules, self.state), [("profile", "power-saver")])
        self.assertEqual(self.engine.evaluate(False, self.rules, self.state), [])

    def test_profile_holds_pause_rules(self):
        self.engine.evaluate(True, self.rules, self.state)
        state = {**self.state, "holds": [dict(Profile="performance")]}
        self.assertEqual(self.engine.evaluate(False, self.rules, state), [])

    def test_battery_aware_service_pauses_rules(self):
        self.assertEqual(self.engine.evaluate(False, replace(self.rules, apply_startup=True), {**self.state, "battery_aware": True}), [])

    def test_missing_service_has_no_direct_write_fallback(self):
        self.assertEqual(self.engine.evaluate(False, replace(self.rules, apply_startup=True), dict(available=False)), [])

    def test_unknown_power_source_is_ignored(self):
        self.assertEqual(self.engine.evaluate(None, replace(self.rules, apply_startup=True), self.state), [])
        self.assertFalse(self.engine.initialized)

    def test_startup_saved_profile_and_refresh(self):
        rules = replace(self.rules, apply_startup=True, saved_profile="balanced", refresh_enabled=True, battery_rate=60)
        self.assertEqual(self.engine.evaluate(False, rules, self.state), [("profile", "balanced"), ("refresh", 60)])

    def test_disabled_has_no_actions(self):
        self.assertEqual(self.engine.evaluate(False, replace(self.rules, enabled=False, apply_startup=True), self.state), [])


class DisplayTests(unittest.TestCase):
    def state(self):
        spec = ("eDP-1", "Vendor", "Product", "PRIVATE-SERIAL")
        modes = [("120", 1920, 1080, 120.0, 1.25, [1.0, 1.25], {"is-current": True}),
                 ("60", 1920, 1080, 60.0, 1.25, [1.0, 1.25], {}),
                 ("other", 1280, 720, 60.0, 1.0, [1.0], {})]
        return (7, [(spec, modes, {"is-builtin": True})], [(0, 0, 1.25, 0, True, [spec], {})], {"layout-mode": 1})

    def test_gnome_rates_keep_resolution(self):
        parsed = parse_mutter(self.state())
        self.assertEqual([m["id"] for m in parsed["outputs"][0]["modes"]], ["60", "120"])
        self.assertNotIn("PRIVATE-SERIAL", json.dumps(parsed))

    def test_gnome_preserves_scale_and_layout(self):
        serial, config, props = mutter_configuration(self.state(), "eDP-1", "60")
        self.assertEqual(serial, 7)
        self.assertEqual(config[0][:5], (0, 0, 1.25, 0, True))
        self.assertEqual(config[0][5][0][:2], ("eDP-1", "60"))

    def test_gnome_does_not_change_resolution(self):
        with self.assertRaises(RuntimeError):
            mutter_configuration(self.state(), "eDP-1", "other")

    def test_disconnected_display_rejected(self):
        with self.assertRaises(RuntimeError):
            mutter_configuration(self.state(), "HDMI-1", "60")

    def test_mirrored_layout_rejected(self):
        serial, monitors, logical, props = self.state()
        spec = monitors[0][0]
        logical[0] = (0, 0, 1.25, 0, True, [spec, spec], {})
        with self.assertRaises(RuntimeError):
            mutter_configuration((serial, monitors, logical, props), "eDP-1", "60")

    def test_kscreen_native_modes_and_scale(self):
        data = {"outputs": [dict(connected=True, enabled=True, name="eDP-1", id=1, currentModeId="a", scale=1.25,
            modes=[dict(id="a", refreshRate=120.002, size=dict(width=1920, height=1080)),
                   dict(id="b", refreshRate=59.963, size=dict(width=1920, height=1080)),
                   dict(id="c", refreshRate=60, size=dict(width=1280, height=720))])]}
        output = parse_kscreen(data)["outputs"][0]
        self.assertEqual(output["scale"], 1.25)
        self.assertEqual([m["id"] for m in output["modes"]], ["b", "a"])


if __name__ == "__main__":
    unittest.main()

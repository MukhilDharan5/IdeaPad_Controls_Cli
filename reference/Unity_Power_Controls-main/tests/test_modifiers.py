"""Exercise modifier restoration with fake keyboards and temporary sysfs."""
from types import SimpleNamespace
from unittest.mock import patch

from evdev import ecodes
from gi.repository import GLib

from test_backend import Fixture
from ideapad_control_center.helper.modifiers import ModifierOverride, MODIFIERS
from ideapad_control_center.helper.writer import ValidatedWriter


class Keyboard:
    def __init__(self, keys=MODIFIERS, active=()):
        self.keys = keys
        self.active = set(active)
        self.events = []
        self.fd = 123
        self.closed = False

    def capabilities(self):
        return {ecodes.EV_KEY: list(self.keys)}

    def active_keys(self):
        return list(self.active)

    def read(self):
        events, self.events = self.events, []
        return iter(events)

    def close(self):
        self.closed = True


class ModifierTests(Fixture):
    def setUp(self):
        super().setUp()
        self.path = self.root / "bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock"
        self.writer = ValidatedWriter(self.fs, profile_managed=lambda: False)
        self.keyboards = {"keyboard": Keyboard()}
        self.manager = ModifierOverride(self.writer, self.keyboards.__getitem__, lambda: list(self.keyboards))
        for method in ("io_add_watch", "timeout_add_seconds", "source_remove"):
            mock = patch("ideapad_control_center.helper.modifiers.GLib." + method, return_value=42)
            mock.start()
            self.addCleanup(mock.stop)
        self.addCleanup(self.manager.close)

    def enable(self, value="1", active=()):
        self.path.write_text(value)
        self.keyboards["keyboard"].active = set(active)
        self.manager.set_enabled("app", True)

    def event(self, key, value, device="keyboard", event_type=ecodes.EV_KEY):
        self.keyboards[device].events.append(SimpleNamespace(type=event_type, code=key, value=value))
        return self.manager.input_ready(123, GLib.IO_IN, device)

    def value(self):
        return self.path.read_text().strip()

    def test_first_press_last_release_and_repeat(self):
        self.enable()
        self.event(ecodes.KEY_LEFTALT, 1)
        self.assertEqual(self.value(), "0")
        self.assertEqual(self.manager.status("app"), (True, True, "1", ""))
        self.event(ecodes.KEY_LEFTCTRL, 1)
        self.event(ecodes.KEY_LEFTALT, 2)
        self.event(ecodes.KEY_F4, 1)
        self.event(ecodes.KEY_LEFTALT, 0)
        self.assertEqual(self.value(), "0")
        self.event(ecodes.KEY_LEFTCTRL, 0)
        self.assertEqual(self.value(), "1")
        self.assertEqual(self.manager.status("app"), (True, False, "", ""))
        self.assertFalse(self.writer.originals)

    def test_all_left_and_right_modifiers(self):
        self.enable()
        for key in MODIFIERS:
            with self.subTest(key=key):
                self.event(key, 1)
                self.assertEqual(self.value(), "0")
                self.event(key, 0)
                self.assertEqual(self.value(), "1")

    def test_off_fn_lock_is_never_enabled(self):
        self.enable("0")
        with patch.object(self.writer, "write_attribute", wraps=self.writer.write_attribute) as write:
            self.event(ecodes.KEY_LEFTSHIFT, 1)
            self.event(ecodes.KEY_LEFTSHIFT, 0)
        write.assert_not_called()
        self.assertEqual(self.value(), "0")

    def test_enable_while_modifier_already_held(self):
        self.enable(active=(ecodes.KEY_RIGHTALT,))
        self.assertEqual(self.value(), "0")
        self.event(ecodes.KEY_RIGHTALT, 0)
        self.assertEqual(self.value(), "1")

    def test_manual_disable_while_held_prevents_restore(self):
        self.enable()
        self.event(ecodes.KEY_LEFTALT, 1)
        self.assertEqual(self.writer.set("app", "fn-lock", "0"), "1")
        self.event(ecodes.KEY_LEFTALT, 0)
        self.assertEqual(self.value(), "0")
        self.assertEqual(self.writer.restore("app", "fn-lock"), "1")
        self.assertEqual(self.value(), "1")

    def test_manual_enable_while_held_preserves_logical_state(self):
        self.enable("0")
        self.event(ecodes.KEY_LEFTALT, 1)
        self.assertEqual(self.writer.set("app", "fn-lock", "1"), "0")
        self.assertEqual(self.value(), "0")
        self.assertEqual(self.manager.logical("0"), "1")
        self.event(ecodes.KEY_LEFTALT, 0)
        self.assertEqual(self.value(), "1")
        self.writer.restore("app", "fn-lock")
        self.assertEqual(self.value(), "0")

    def test_restore_original_while_held_does_not_enable_fn_early(self):
        self.enable()
        self.writer.set("app", "fn-lock", "0")
        self.event(ecodes.KEY_LEFTALT, 1)
        self.writer.restore("app", "fn-lock")
        self.assertEqual(self.value(), "0")
        self.assertFalse(self.writer.originals)
        self.event(ecodes.KEY_LEFTALT, 0)
        self.assertEqual(self.value(), "1")

    def test_multiple_keyboards_wait_for_last_modifier(self):
        self.keyboards["second"] = Keyboard()
        self.enable()
        self.event(ecodes.KEY_LEFTCTRL, 1)
        self.event(ecodes.KEY_RIGHTSHIFT, 1, "second")
        self.event(ecodes.KEY_LEFTCTRL, 0)
        self.assertEqual(self.value(), "0")
        self.event(ecodes.KEY_RIGHTSHIFT, 0, "second")
        self.assertEqual(self.value(), "1")

    def test_disable_while_held_restores_and_closes_devices(self):
        self.enable()
        self.event(ecodes.KEY_LEFTALT, 1)
        self.manager.set_enabled("app", False)
        self.assertEqual(self.value(), "1")
        self.assertTrue(self.keyboards["keyboard"].closed)
        self.assertFalse(self.manager.devices)
        self.assertFalse(self.manager.timer)

    def test_close_restores_temporary_state(self):
        self.enable(active=(ecodes.KEY_LEFTALT,))
        self.manager.close()
        self.assertEqual(self.value(), "1")
        self.assertFalse(self.manager.owners)

    def test_late_enable_cannot_restart_listener_during_shutdown(self):
        self.enable(active=(ecodes.KEY_LEFTALT,))
        self.manager.close()
        with self.assertRaisesRegex(ValueError, "stopping"):
            self.manager.set_enabled("app", True)
        self.assertFalse(self.manager.devices)
        self.assertEqual(self.value(), "1")

    def test_multiple_owners_are_independent(self):
        self.enable(active=(ecodes.KEY_LEFTALT,))
        self.manager.set_enabled("second-app", True)
        self.manager.set_enabled("app", False)
        self.assertEqual(self.value(), "0")
        self.assertFalse(self.manager.status("app")[0])
        self.assertTrue(self.manager.status("second-app")[0])
        self.manager.set_enabled("second-app", False)
        self.assertEqual(self.value(), "1")

    def test_syn_dropped_resyncs_held_state(self):
        self.enable(active=(ecodes.KEY_LEFTALT,))
        self.event(ecodes.SYN_DROPPED, 0, event_type=ecodes.EV_SYN)
        self.event(ecodes.KEY_LEFTALT, 0)
        self.assertEqual(self.value(), "0")
        self.keyboards["keyboard"].active.clear()
        self.event(ecodes.SYN_REPORT, 0, event_type=ecodes.EV_SYN)
        self.assertEqual(self.value(), "1")

    def test_disconnect_keyboard_restores_fn_lock(self):
        self.enable(active=(ecodes.KEY_LEFTALT,))
        self.manager.input_ready(123, GLib.IO_HUP, "keyboard")
        self.assertEqual(self.value(), "1")
        self.assertFalse(self.manager.devices)

    def test_hotplug_removal_and_addition(self):
        self.enable(active=(ecodes.KEY_LEFTALT,))
        self.keyboards.clear()
        self.manager.refresh()
        self.assertEqual(self.value(), "1")
        self.assertIn("Waiting", self.manager.status("app")[3])
        self.keyboards["second"] = Keyboard(active=(ecodes.KEY_RIGHTSHIFT,))
        self.manager.refresh()
        self.assertEqual(self.value(), "0")
        self.assertEqual(self.manager.status("app")[3], "")

    def test_no_readable_keyboard_fails_without_changing_fn_lock(self):
        self.keyboards.clear()
        self.path.write_text("1")
        with self.assertRaisesRegex(ValueError, "No readable keyboard"):
            self.manager.set_enabled("app", True)
        self.assertEqual(self.value(), "1")
        self.assertFalse(self.manager.owners)

    def test_mouse_is_closed_and_never_monitored(self):
        mouse = Keyboard(keys=(ecodes.BTN_LEFT,))
        self.keyboards["mouse"] = mouse
        self.enable()
        self.assertTrue(mouse.closed)
        self.assertNotIn("mouse", self.manager.devices)

    def test_nonmodifier_keys_are_not_retained(self):
        self.enable()
        for code in (ecodes.KEY_A, ecodes.KEY_F4, ecodes.KEY_ENTER, ecodes.KEY_LEFTMETA):
            self.event(code, 1)
        self.assertFalse(self.manager.held["keyboard"])
        self.assertEqual(self.value(), "1")

    def test_write_failure_rolls_back_and_reports_error(self):
        self.enable()
        with patch.object(self.writer, "write_attribute", side_effect=OSError("write denied")):
            self.event(ecodes.KEY_LEFTALT, 1)
        self.assertEqual(self.value(), "1")
        self.assertFalse(self.manager.devices)
        self.assertIn("unavailable", self.manager.status("app")[3])

    def test_failed_restore_keeps_original_for_retry(self):
        self.enable(active=(ecodes.KEY_LEFTALT,))
        with patch.object(self.writer, "write_attribute", side_effect=OSError("write denied")):
            with self.assertRaises(OSError):
                self.manager.set_enabled("app", False)
        self.assertEqual(self.manager.baseline, "1")
        self.manager.set_enabled("app", False)
        self.assertEqual(self.value(), "1")

    def test_disconnect_retries_a_failed_restoration_without_input_capture(self):
        self.enable(active=(ecodes.KEY_LEFTALT,))
        with patch.object(self.writer, "write_attribute", side_effect=OSError("temporarily unavailable")):
            self.manager.forget("app")
            self.assertEqual(self.manager.refresh(), GLib.SOURCE_CONTINUE)
        self.assertFalse(self.manager.owners)
        self.assertFalse(self.manager.devices)
        self.assertEqual(self.manager.baseline, "1")
        self.assertEqual(self.manager.refresh(), GLib.SOURCE_REMOVE)
        self.assertEqual(self.value(), "1")

    def test_invalid_state_does_not_discard_original(self):
        self.enable(active=(ecodes.KEY_LEFTALT,))
        self.path.write_text("invalid")
        with self.assertRaisesRegex(ValueError, "unreadable"):
            self.manager.set_enabled("app", False)
        self.assertEqual(self.manager.baseline, "1")
        self.path.write_text("0")

    def test_unverified_model_cannot_enable_listener(self):
        self.put("class/dmi/id/product_name", "82K1")
        with self.assertRaisesRegex(ValueError, "82K2"):
            self.manager.set_enabled("app", True)
        self.assertFalse(self.manager.devices)

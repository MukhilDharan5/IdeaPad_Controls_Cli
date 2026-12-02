import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
import xml.etree.ElementTree as ET

from gi.repository import Gio, GLib

from ideapad_control_center import APP_ID
from ideapad_control_center.helper.service import ADMIN_ACTION, Helper
from ideapad_control_center.hardware.controls import HELPER, invoke


def authorization_reply(authorized):
    # Exactly the wire signature documented by Polkit; the old flat fixture hid
    # the real-device "expected 3, got 1" regression.
    return GLib.Variant("((bba{ss}))", ((authorized, not authorized, {}),)).unpack()


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.helper = object.__new__(Helper)
        self.helper.bus = object()
        self.helper.writer = MagicMock()
        self.helper.modifiers = MagicMock()
        self.helper.media = MagicMock()
        self.helper.authorized_senders = {}
        self.invocation = MagicMock()
        self.idle = patch("ideapad_control_center.helper.service.GLib.idle_add", side_effect=lambda fn, *args: fn(*args))
        self.idle.start()
        self.addCleanup(self.idle.stop)

    def test_denial_never_reaches_writer(self):
        with patch("ideapad_control_center.helper.service.call", side_effect=[(1000,), authorization_reply(False)]):
            self.helper.execute(":1.99", "SetControl", ("cpu-boost", "0", True), self.invocation)
        self.helper.writer.set.assert_not_called()
        self.invocation.return_dbus_error.assert_called_once()
        self.assertIn("denied", self.invocation.return_dbus_error.call_args.args[1])

    def test_polkit_subject_is_unique_sender(self):
        self.helper.writer.set.return_value = "1"
        with patch("ideapad_control_center.helper.service.call", side_effect=[(1000,), authorization_reply(True), (1000,)]) as call:
            self.helper.execute(":1.99", "SetControl", ("cpu-boost", "0", True), self.invocation)
        args = call.call_args_list[1].args[5].unpack()
        self.assertEqual(args[0], ("system-bus-name", {"name": ":1.99"}))
        self.assertEqual(args[1], ADMIN_ACTION)
        self.assertEqual(args[3], 1)
        self.helper.writer.set.assert_called_once_with(":1.99", "cpu-boost", "0")

    def test_noninteractive_request_does_not_prompt(self):
        with patch("ideapad_control_center.helper.service.call", side_effect=[(1000,), authorization_reply(False)]) as call:
            self.helper.execute(":1.99", "SetControl", ("cpu-boost", "0", False), self.invocation)
        self.assertEqual(call.call_args.args[5].unpack()[3], 0)

    def test_fn_lock_uses_session_polkit_action(self):
        self.helper.writer.set.return_value = "0"
        with patch("ideapad_control_center.helper.service.call", side_effect=[(1000,), authorization_reply(True), (1000,)]) as call:
            self.helper.execute(":1.99", "SetControl", ("fn-lock", "1", True), self.invocation)
        self.assertEqual(call.call_args_list[1].args[5].unpack()[1], ADMIN_ACTION)
        self.helper.writer.set.assert_called_once_with(":1.99", "fn-lock", "1")

    def test_session_requires_active_local_admin_authorization(self):
        policy = Path(__file__).resolve().parent.parent / "data" / (APP_ID + ".policy")
        actions = {action.attrib["id"]: action for action in ET.parse(policy).getroot().findall("action")}
        self.assertEqual(set(actions), {ADMIN_ACTION})
        defaults = actions[ADMIN_ACTION].find("defaults")
        self.assertEqual(defaults.findtext("allow_any"), "no")
        self.assertEqual(defaults.findtext("allow_inactive"), "no")
        self.assertEqual(defaults.findtext("allow_active"), "auth_admin")

    def test_sender_disappearing_after_auth_rejects_write(self):
        with patch("ideapad_control_center.helper.service.call", side_effect=[(1000,), authorization_reply(True), GLib.Error("Sender disappeared")]):
            self.helper.execute(":1.99", "SetControl", ("cpu-boost", "0", True), self.invocation)
        self.helper.writer.set.assert_not_called()
        self.invocation.return_dbus_error.assert_called_once()
        self.assertFalse(self.helper.authorized_senders)

    def test_unknown_operation_is_rejected_before_auth(self):
        with patch("ideapad_control_center.helper.service.call") as call:
            self.helper.execute(":1.99", "SetControl", ("/proc/acpi/call", "1", True), self.invocation)
        call.assert_not_called()
        self.helper.writer.set.assert_not_called()

    def test_restore_also_requires_authorization(self):
        with patch("ideapad_control_center.helper.service.call", side_effect=[(1000,), authorization_reply(False)]):
            self.helper.execute(":1.99", "RestoreControl", ("cpu-boost", True), self.invocation)
        self.helper.writer.restore.assert_not_called()

    def test_unlock_once_covers_all_controls_and_restore(self):
        with patch("ideapad_control_center.helper.service.call", side_effect=[
                (1000,), authorization_reply(True), (1000,), (1000,), (1000,), (1000,)]) as call:
            self.helper.execute(":1.99", "Unlock", (True,), self.invocation)
            self.assertEqual(self.invocation.return_value.call_args.args[0].unpack(), (True,))
            self.helper.writer.set.return_value = "0"
            self.helper.execute(":1.99", "SetControl", ("fn-lock", "1", True), self.invocation)
            self.helper.writer.set.return_value = "1"
            self.helper.execute(":1.99", "SetControl", ("cpu-boost", "0", True), self.invocation)
            self.helper.writer.restore.return_value = "0"
            self.helper.execute(":1.99", "RestoreControl", ("fn-lock", True), self.invocation)
        auth_calls = [c for c in call.call_args_list if c.args[4] == "CheckAuthorization"]
        self.assertEqual(len(auth_calls), 1)
        self.helper.writer.set.assert_any_call(":1.99", "fn-lock", "1")
        self.helper.writer.set.assert_any_call(":1.99", "cpu-boost", "0")
        self.helper.writer.restore.assert_called_once_with(":1.99", "fn-lock")
        self.invocation.return_dbus_error.assert_not_called()

    def test_other_connection_cannot_use_unlocked_session(self):
        self.helper.authorized_senders[":1.99"] = 1000
        with patch("ideapad_control_center.helper.service.call", side_effect=[(1000,), authorization_reply(False)]):
            self.helper.execute(":1.100", "SetControl", ("fn-lock", "1", False), self.invocation)
        self.helper.writer.set.assert_not_called()

    def test_cached_session_still_requires_live_sender(self):
        self.helper.authorized_senders[":1.99"] = 1000
        with patch("ideapad_control_center.helper.service.call", side_effect=GLib.Error("Sender disappeared")):
            self.helper.execute(":1.99", "SetControl", ("fn-lock", "1", True), self.invocation)
        self.helper.writer.set.assert_not_called()

    def test_disconnect_drops_admin_access_and_originals(self):
        self.helper.authorized_senders[":1.99"] = 1000
        self.helper.pool = MagicMock()
        self.helper.pool.submit.side_effect = lambda fn, *args: fn(*args)
        self.helper.owner_changed(None, None, None, None, None, GLib.Variant("(sss)", (":1.99", ":1.99", "")))
        self.assertFalse(self.helper.authorized_senders)
        self.helper.writer.forget.assert_called_once_with(":1.99")
        self.helper.modifiers.forget.assert_called_with(":1.99")

    def test_denial_cannot_start_modifier_listener(self):
        with patch("ideapad_control_center.helper.service.call", side_effect=[(1000,), authorization_reply(False)]):
            self.helper.execute(":1.99", "SetModifierOverride", (True, True), self.invocation)
        self.helper.modifiers.set_enabled.assert_not_called()
        self.invocation.return_dbus_error.assert_called_once()

    def test_media_activation_never_prompts_or_bypasses_authorization(self):
        with patch("ideapad_control_center.helper.service.call", side_effect=[(1000,), authorization_reply(False)]) as call:
            self.helper.execute(":1.99", "SetMediaFnLock", (True,), self.invocation)
        self.assertEqual(call.call_args.args[5].unpack()[3], 0)
        self.helper.media.set_active.assert_not_called()
        self.invocation.return_dbus_error.assert_called_once()

    def test_media_activation_reuses_unlocked_connection(self):
        self.helper.authorized_senders[":1.99"] = 1000
        self.helper.media.set_active.return_value = True
        with patch("ideapad_control_center.helper.service.call", return_value=(1000,)):
            self.helper.execute(":1.99", "SetMediaFnLock", (True,), self.invocation)
        self.helper.media.set_active.assert_called_once_with(":1.99", True)
        self.assertEqual(self.invocation.return_value.call_args.args[0].unpack(), (True,))

    def test_modifier_listener_reuses_admin_session(self):
        self.helper.authorized_senders[":1.99"] = 1000
        self.helper.modifiers.set_enabled.return_value = True
        with patch("ideapad_control_center.helper.service.call", return_value=(1000,)) as call:
            self.helper.execute(":1.99", "SetModifierOverride", (True, True), self.invocation)
        self.assertEqual(call.call_args.args[4], "GetConnectionUnixUser")
        self.helper.modifiers.set_enabled.assert_called_once_with(":1.99", True)
        self.assertEqual(self.invocation.return_value.call_args.args[0].unpack(), (True,))

    def test_modifier_status_does_not_prompt(self):
        self.helper.modifiers.status.return_value = (True, True, "1", "")
        with patch("ideapad_control_center.helper.service.call") as call:
            self.helper.execute(":1.99", "GetModifierOverride", (), self.invocation)
        call.assert_not_called()
        self.helper.modifiers.status.assert_called_once_with(":1.99")
        self.assertEqual(self.invocation.return_value.call_args.args[0].unpack(), (True, True, "1", ""))

    def test_denied_unlock_does_not_cache_session(self):
        with patch("ideapad_control_center.helper.service.call", side_effect=[(1000,), authorization_reply(False)]):
            self.helper.execute(":1.99", "Unlock", (True,), self.invocation)
        self.assertFalse(self.helper.authorized_senders)
        self.helper.writer.set.assert_not_called()

    def test_well_known_name_cannot_request_admin_access(self):
        with patch("ideapad_control_center.helper.service.call") as call:
            self.helper.execute(APP_ID, "Unlock", (True,), self.invocation)
        call.assert_not_called()
        self.assertFalse(self.helper.authorized_senders)


class ClientErrorTests(unittest.TestCase):
    def test_remote_error_has_no_dbus_prefix(self):
        error = Gio.DBusError.new_for_dbus_error(HELPER + ".Failed", "Administrator authorization was denied or cancelled")
        with patch("ideapad_control_center.hardware.controls.connection") as connection:
            connection.return_value.call_sync.side_effect = error
            with self.assertRaisesRegex(RuntimeError, "^Administrator authorization was denied or cancelled$"):
                invoke("Unlock", GLib.Variant("(b)", (True,)), True)

    def test_old_helper_requests_rpm_upgrade(self):
        error = Gio.DBusError.new_for_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", "No Unlock method")
        with patch("ideapad_control_center.hardware.controls.connection") as connection:
            connection.return_value.call_sync.side_effect = error
            with self.assertRaisesRegex(RuntimeError, "Install the latest RPM"):
                invoke("Unlock", GLib.Variant("(b)", (True,)), True)


if __name__ == "__main__":
    unittest.main()

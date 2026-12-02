"""Fullscreen media matching and temporary Fn Lock restoration."""
from unittest.mock import patch

from evdev import ecodes

from test_backend import Fixture
from test_modifiers import Keyboard
from ideapad_control_center.helper.media import MediaFnLock
from ideapad_control_center.helper.modifiers import ModifierOverride
from ideapad_control_center.helper.writer import ValidatedWriter
from ideapad_control_center.integrations.media import MediaService, fullscreen_media, media_property


class MediaMatchingTests(Fixture):
    def test_browser_and_local_player_match_fullscreen_window(self):
        for app in ("firefox", "google-chrome", "org.videolan.VLC", "mpv"):
            root = {"DesktopEntry": app}
            window = (True, "/usr/share/applications/" + app + ".desktop", "other")
            self.assertTrue(fullscreen_media(root, {"PlaybackStatus": "Playing"}, window))
            self.assertTrue(fullscreen_media(root, {"PlaybackStatus": "Paused"}, window))
            self.assertFalse(fullscreen_media(root, {"PlaybackStatus": "Stopped"}, window))
            self.assertFalse(fullscreen_media(root, {"PlaybackStatus": "Playing"}, (False, app, app)))

    def test_background_audio_does_not_match_unrelated_fullscreen_app(self):
        self.assertFalse(fullscreen_media({"DesktopEntry": "vlc", "Fullscreen": True},
            {"PlaybackStatus": "Playing"}, (True, "game", "game")))
        self.assertFalse(fullscreen_media({}, {"PlaybackStatus": "Playing"}, (True, "", "")))

    def test_non_kde_uses_explicit_mpris_fullscreen(self):
        self.assertTrue(fullscreen_media({"Fullscreen": True}, {"PlaybackStatus": "Playing"}))
        self.assertFalse(fullscreen_media({}, {"PlaybackStatus": "Playing"}))
        self.assertFalse(fullscreen_media({"Fullscreen": False}, {"PlaybackStatus": "Paused"}))

    def test_disappearing_players_are_ignored(self):
        from gi.repository import GLib
        with patch("ideapad_control_center.integrations.media.connection"), \
             patch("ideapad_control_center.integrations.media.names", return_value=["org.mpris.MediaPlayer2.vlc"]), \
             patch("ideapad_control_center.integrations.media.call", side_effect=GLib.Error("Gone")):
            self.assertFalse(MediaService().read()[0])

    def test_detection_requests_only_allowlisted_properties(self):
        read = {"DesktopEntry": "vlc", "Fullscreen": True, "PlaybackStatus": "Playing"}
        with patch("ideapad_control_center.integrations.media.connection"), \
             patch("ideapad_control_center.integrations.media.names", return_value=["org.mpris.MediaPlayer2.vlc"]), \
             patch("ideapad_control_center.integrations.media.call",
                   side_effect=lambda *a, **kw: (read[a[5].unpack()[1]],)) as request:
            self.assertTrue(MediaService().read()[0])
        self.assertEqual({c.args[4] for c in request.call_args_list}, {"Get"})
        self.assertEqual({c.args[5].unpack()[1] for c in request.call_args_list}, set(read))

    def test_missing_optional_fullscreen_property_is_false(self):
        from gi.repository import GLib
        with patch("ideapad_control_center.integrations.media.call", side_effect=GLib.Error("Unknown property")):
            self.assertFalse(media_property(None, "player", "interface", "Fullscreen", False))


class MediaFnLockTests(Fixture):
    def setUp(self):
        super().setUp()
        self.path = self.root / "bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock"
        self.writer = ValidatedWriter(self.fs, profile_managed=lambda: False)
        self.media = MediaFnLock(self.writer)
        self.addCleanup(self.media.close)

    def value(self):
        return self.path.read_text().strip()

    def test_enter_exit_and_disconnect_restore_without_restore_history(self):
        self.assertTrue(self.media.set_active("app", True))
        self.assertEqual(self.value(), "1")
        with patch.object(self.writer, "write_attribute", wraps=self.writer.write_attribute) as write:
            self.media.set_active("app", True)
            write.assert_not_called()
        self.media.set_active("app", False)
        self.assertEqual(self.value(), "0")
        self.media.set_active("app", True)
        self.media.forget("app")
        self.assertEqual(self.value(), "0")
        self.assertFalse(self.writer.originals)

    def test_existing_on_state_is_preserved(self):
        self.path.write_text("1")
        self.assertFalse(self.media.set_active("app", True))
        self.media.set_active("app", False)
        self.assertEqual(self.value(), "1")

    def test_manual_on_and_off_take_precedence(self):
        for chosen in ("1", "0"):
            with self.subTest(chosen=chosen):
                self.path.write_text("0")
                self.media.set_active("app", True)
                self.writer.set("app", "fn-lock", chosen)
                self.media.set_active("app", False)
                self.assertEqual(self.value(), chosen)

    def test_existing_restore_original_is_preserved(self):
        self.writer.set("app", "fn-lock", "1")
        self.writer.set("app", "fn-lock", "0")
        originals = self.writer.originals.copy()
        self.media.set_active("app", True)
        self.media.set_active("app", False)
        self.assertEqual(self.writer.originals, originals)

    def test_multiple_owners_restore_after_last_disconnect(self):
        self.media.set_active("a", True)
        self.media.set_active("b", True)
        self.media.forget("a")
        self.assertEqual(self.value(), "1")
        self.media.forget("b")
        self.assertEqual(self.value(), "0")

    def test_close_restores_and_rejects_late_activation(self):
        self.media.set_active("app", True)
        self.media.close()
        self.assertEqual(self.value(), "0")
        with self.assertRaisesRegex(ValueError, "stopping"):
            self.media.set_active("app", True)

    def test_failed_write_rolls_back(self):
        with patch.object(self.writer, "write_attribute", side_effect=OSError("Failed")):
            with self.assertRaises(OSError):
                self.media.set_active("app", True)
        self.assertEqual(self.value(), "0")
        self.assertFalse(self.media.owners)
        self.assertFalse(self.writer.originals)

    def test_failed_restoration_can_retry(self):
        self.media.set_active("app", True)
        with patch.object(self.writer, "write_attribute", side_effect=OSError("Failed")):
            with self.assertRaises(OSError):
                self.media.set_active("app", False)
        self.assertTrue(self.media.changed)
        self.media.set_active("app", False)
        self.assertEqual(self.value(), "0")

    def test_modifier_release_after_media_exit_does_not_restore_on(self):
        keyboard = Keyboard(active=(ecodes.KEY_LEFTALT,))
        modifiers = ModifierOverride(self.writer, lambda _: keyboard, lambda: ["keyboard"])
        with patch("ideapad_control_center.helper.modifiers.GLib.io_add_watch", return_value=42), \
             patch("ideapad_control_center.helper.modifiers.GLib.timeout_add_seconds", return_value=43), \
             patch("ideapad_control_center.helper.modifiers.GLib.source_remove"):
            modifiers.set_enabled("app", True)
            self.media.set_active("app", True)
            self.assertEqual(self.value(), "0")
            self.assertEqual(modifiers.logical("0"), "1")
            self.media.set_active("app", False)
            modifiers.held["keyboard"].clear()
            modifiers.reconcile()
            self.assertEqual(self.value(), "0")
            modifiers.close()

    def test_modifier_release_during_media_restores_on_until_exit(self):
        modifiers = ModifierOverride(self.writer)
        modifiers.owners.add("app")
        modifiers.held["keyboard"] = {ecodes.KEY_LEFTALT}
        modifiers.path = self.path
        self.media.set_active("app", True)
        self.assertEqual(self.value(), "0")
        modifiers.held.clear()
        modifiers.reconcile()
        self.assertEqual(self.value(), "1")
        self.media.set_active("app", False)
        self.assertEqual(self.value(), "0")
        modifiers.close()

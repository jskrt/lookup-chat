# SPDX-License-Identifier: MIT
"""Smoke tests for the GTK windows (skipped without a display; CI runs them under Xvfb)."""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

HAVE_DISPLAY = Gtk.init_check() if hasattr(Gtk, "init_check") else bool(os.environ.get("DISPLAY")
                                                                          or os.environ.get("WAYLAND_DISPLAY"))
if HAVE_DISPLAY:
    Adw.init()
    from lookup_chat import history, ui  # noqa: E402
    from lookup_chat.providers import Provider  # noqa: E402
    from test_core import SERVER, TempConfig  # noqa: E402


def wait_until(cond, timeout=10):
    ctx = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        ctx.iteration(False)
        time.sleep(0.01)


@unittest.skipUnless(HAVE_DISPLAY, "needs a display")
class TestPopup(TempConfig):
    def setUp(self):
        super().setUp()
        p = Provider(pid="mock", name="Mock", type="openai", base_url=SERVER.url + "/v1",
                     api_key="good-key", model="gpt-test-mini", models=["gpt-test-mini", "gpt-test-large"])
        patcher = mock.patch.object(ui, "load_choices", return_value=({"mock": p}, [
            ("mock", "gpt-test-mini"), ("mock", "gpt-test-large")], 0))
        patcher.start()
        self.addCleanup(patcher.stop)

    @classmethod
    def setUpClass(cls):
        cls.real_load_choices = staticmethod(ui.load_choices)
        cls.app = Adw.Application(application_id="io.github.jskrt.LookupChat.Test",
                                  flags=Gio.ApplicationFlags.NON_UNIQUE)
        cls.app.register(None)

    def test_question_streams_into_a_bubble_and_is_saved(self):
        win = ui.LookupWindow(self.app, "what is a test?", "ask")
        wait_until(lambda: win._history and win._history[-1]["role"] == "assistant")
        self.assertIn("what is a test?", win._history[-1]["content"])
        self.assertEqual(win._last_ai.meta.get_text(), "Mock · gpt-test-mini")
        self.assertTrue(win.chips_revealer.get_reveal_child())
        self.assertEqual(history.load()[0]["title"], "what is a test?")
        # A follow-up with the other model sees the whole conversation.
        win.model_menu.set_selected(1)
        win.send("and more?")
        wait_until(lambda: len(win._history) == 4)
        self.assertIn("[gpt-test-large] 4 messages", win._history[-1]["content"])
        win.close()

    def test_local_models_get_the_profile_and_cloud_ones_dont(self):
        from lookup_chat import archive
        with open(os.path.join(self.tmp.name, "profile.md"), "w") as f:
            f.write("My name is Test Person.")
        with mock.patch.object(archive, "PROFILE", os.path.join(self.tmp.name, "profile.md")), \
             mock.patch.object(archive, "relevant_notes", return_value=("", 0)):
            SERVER.requests.clear()
            win = ui.LookupWindow(self.app, "who am i?", "ask")  # the mock server is on 127.0.0.1: local
            wait_until(lambda: win._history and win._history[-1]["role"] == "assistant")
            system = SERVER.requests[-1]["body"]["messages"][0]["content"]
            self.assertIn("My name is Test Person.", system)
            self.assertIn("knows your profile", win._last_ai.meta.get_text())
            win.close()

    def test_stop_keeps_the_partial_answer(self):
        win = ui.LookupWindow(self.app, "slow", "ask")
        wait_until(lambda: win._last_ai is None and win.messages.get_last_child()
                   and getattr(win.messages.get_last_child(), "text", ""))
        win.stop()
        wait_until(lambda: win._job is None)
        self.assertTrue(win._history[-1]["meta"].endswith("stopped"))
        self.assertTrue(win._history[-1]["content"].startswith("word0"))
        win.close()

    def test_errors_offer_retry(self):
        with mock.patch.object(ui.Provider, "chat", side_effect=ui.ProviderError("boom")):
            win = ui.LookupWindow(self.app, "fails?", "ask")
            wait_until(lambda: win._job is None and win.messages.get_last_child().role == "error")
        self.assertEqual(win._history[-1]["role"], "user")  # kept for "Try again"
        win.retry(win.messages.get_last_child())
        wait_until(lambda: win._history[-1]["role"] == "assistant")
        win.close()

    def test_saved_model_is_selected_even_when_not_first(self):
        from lookup_chat import config as cfgmod
        cfg = cfgmod.load()
        cfg.add_section("ollama")
        for k, v in {"preset": "ollama", "key": "none", "model": "zeta", "models": "alpha,beta,zeta"}.items():
            cfg.set("ollama", k, v)
        cfg.set("general", "provider", "ollama")
        cfgmod.save(cfg)
        with mock.patch.object(ui, "load_choices", self.real_load_choices):
            providers, entries, default = ui.load_choices()
        self.assertEqual(entries[default], ("ollama", "zeta"))

    def test_deleted_local_models_drop_out_of_the_menu(self):
        from lookup_chat import config as cfgmod
        cfg = cfgmod.load()
        cfg.add_section("mock")
        for k, v in {"preset": "custom", "type": "openai", "name": "Mock", "base_url": SERVER.url + "/v1",
                     "key": "none", "model": "gone-model", "models": "gone-model,gpt-test-mini"}.items():
            cfg.set("mock", k, v)
        cfg.set("general", "provider", "mock")
        cfgmod.save(cfg)
        with mock.patch.object(ui, "load_choices", self.real_load_choices):
            win = ui.LookupWindow(self.app, "", "chat")
            wait_until(lambda: ("mock", "gone-model") not in win.entries)
        self.assertEqual(win.current()[1], "gpt-test-mini")  # switched to an existing model
        saved = cfgmod.load()
        self.assertEqual(saved.get("mock", "models"), "gpt-test-large,gpt-test-mini")
        win.close()

    def test_settings_dialog_opens(self):
        from lookup_chat.settings import SettingsDialog
        win = ui.LookupWindow(self.app, "", "chat")
        win.present()
        with mock.patch("lookup_chat.settings.detect", return_value=[]):
            dialog = SettingsDialog()
            dialog.present(win)
            wait_until(lambda: dialog.get_mapped(), timeout=5)
        dialog.close()
        win.close()


if __name__ == "__main__":
    unittest.main()

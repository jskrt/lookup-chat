# SPDX-License-Identifier: MIT
"""The Look Up popup: dictionary and Wikipedia first, then a streaming chat with the chosen AI model."""
import os
import re
import sys
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk  # noqa: E402

from . import archive, config, history, markdown, portal, sources, terminal  # noqa: E402
from .providers import Cancelled, Provider, ProviderError, claude_path, transcript  # noqa: E402
from .settings import SettingsDialog  # noqa: E402
from .widgets import CSS as WIDGET_CSS  # noqa: E402
from .widgets import Bubble, DefinitionCard, WikiCard, chip, copy_text, icon_button  # noqa: E402

WORD_RE = re.compile(r"^[A-Za-z][A-Za-z'\-]{0,40}$")
SETUP_ITEM = "Set up providers…"
SCREENSHOT_PROMPT = "What's in this screenshot? Explain it briefly."
LANGUAGES = {"en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
             "pt": "Portuguese", "nl": "Dutch", "sv": "Swedish", "pl": "Polish", "ru": "Russian",
             "uk": "Ukrainian", "tr": "Turkish", "ar": "Arabic", "he": "Hebrew", "hi": "Hindi",
             "pa": "Punjabi", "bn": "Bengali", "zh": "Chinese", "ja": "Japanese", "ko": "Korean",
             "vi": "Vietnamese", "id": "Indonesian", "th": "Thai", "el": "Greek", "cs": "Czech"}

CSS = WIDGET_CSS + """
/* composer: one rounded bar holding the screenshot button, entry, model menu and send/stop */
.composer {
  background: alpha(currentColor, 0.06);
  border: 1px solid alpha(currentColor, 0.10);
  border-radius: 24px;
  padding: 4px 5px 4px 6px;
  transition: border-color 150ms, background 150ms;
}
.composer:focus-within { border-color: alpha(@accent_color, 0.6); background: alpha(currentColor, 0.04); }
entry.composer-entry, entry.composer-entry:focus-within {
  background: none; border: none; box-shadow: none; outline: none; padding-left: 4px; min-height: 36px;
}
.composer > button.flat { min-height: 32px; min-width: 32px; padding: 0; border-radius: 16px; }

/* model menu: plain dim text until hovered */
dropdown.model-menu > button {
  background: none; border: none; box-shadow: none;
  min-height: 28px; padding: 0 6px 0 10px; border-radius: 14px;
  font-size: 0.85em; font-weight: normal; color: alpha(currentColor, 0.6);
  transition: background 150ms, color 150ms;
}
dropdown.model-menu > button:hover { background: alpha(currentColor, 0.08); color: currentColor; }
dropdown.model-menu > button:checked { background: alpha(currentColor, 0.12); color: currentColor; }

button.send { min-width: 34px; min-height: 34px; padding: 0; }
button.send:disabled { background: alpha(currentColor, 0.1); color: alpha(currentColor, 0.4); }

.attachment { background: alpha(currentColor, 0.07); border-radius: 10px; padding: 4px 4px 4px 8px; }
.attachment picture { border-radius: 6px; }
"""


def debug(msg, _t0=time.monotonic()):
    """LOOKUP_CHAT_DEBUG=1 prints timings to stderr; =/path/to/file appends them there."""
    dest = os.environ.get("LOOKUP_CHAT_DEBUG")
    if not dest:
        return
    line = f"lookup-chat[{os.getpid()}] +{(time.monotonic() - _t0) * 1000:.0f}ms: {msg}"
    if dest.startswith("/"):
        with open(dest, "a") as f:
            f.write(line + "\n")
    else:
        print(line, file=sys.stderr, flush=True)


def thumbnail(png, size=72):
    """A small square texture of a screenshot, for the attachment chip."""
    loader = GdkPixbuf.PixbufLoader.new_with_type("png")
    loader.write(png)
    loader.close()
    pix = loader.get_pixbuf()
    scale = size / max(pix.get_width(), pix.get_height())
    small = pix.scale_simple(max(1, int(pix.get_width() * scale)), max(1, int(pix.get_height() * scale)),
                             GdkPixbuf.InterpType.BILINEAR)
    return Gdk.Texture.new_for_pixbuf(small)


def user_language():
    for name in GLib.get_language_names():
        code = name.split("_")[0].split(".")[0].lower()
        if code in LANGUAGES:
            return LANGUAGES[code]
    return "English"


def time_ago(t):
    s = time.time() - t
    for unit, n in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if s >= n:
            k = int(s // n)
            return f"{k} {unit}{'s' * (k != 1)} ago"
    return "just now"


def load_choices():
    """(providers by id, menu entries [(pid, model)], default index) from the settings file.

    With no settings, Claude Code is used if it's installed (the 1.0 behavior)."""
    cfg = config.load()
    providers = {pid: Provider.from_config(cfg, pid) for pid in config.providers(cfg)}
    if not providers and claude_path():
        p = Provider.from_preset("claude-code")
        p.model = os.environ.get("LOOKUP_CHAT_MODEL", "haiku")
        p.models = ["haiku", "sonnet", "opus"]
        providers["claude-code"] = p
    override = os.environ.get("LOOKUP_CHAT_PROVIDER")
    # The default provider comes first (config.providers); its saved model is the default entry,
    # wherever it sits in that provider's model list.
    chosen = override if override in providers else next(iter(providers), None)
    entries, default = [], 0
    for pid, p in providers.items():
        models = p.models or [p.model]
        if p.model and p.model not in models:
            models = [p.model, *models]
        for m in models:
            if pid == chosen and m == p.model:
                default = len(entries)
            entries.append((pid, m))
    env_model = os.environ.get("LOOKUP_CHAT_MODEL")
    if env_model and entries:
        pid = entries[default][0]
        entries.insert(default, (pid, env_model))
    return providers, entries, default


# ---- window ------------------------------------------------------------------------

class LookupWindow(Adw.ApplicationWindow):
    def __init__(self, app, text, mode):
        super().__init__(application=app, title="Look Up", default_width=620, default_height=620)
        self._history = []          # [{"role", "content", "images"?, "meta"?}] shared by every provider
        self._states = {}           # provider id -> backend state (Claude Code session)
        self._job = None            # (generation, cancel Event) of the running AI request
        self._generation = 0
        self._first_text = ""
        self._first_row = None      # the first user bubble; reference cards go right after it
        self._last_ai = None        # newest AI bubble (gets the "try again" button)
        self._images = []           # screenshot attached to the next message
        self._history_id = None
        self.providers, self.entries, default = load_choices()

        # ---- header ----
        header = Adw.HeaderBar(title_widget=Adw.WindowTitle(title="Look Up"))
        self.title_widget = header.get_title_widget()
        header.pack_start(icon_button("list-add-symbolic", "New chat (Ctrl+N)", self.reset))
        header.pack_start(icon_button("document-open-recent-symbolic", "Recent look-ups (Ctrl+H)",
                                      self.show_history))
        menu = Gio.Menu()
        menu.append("Settings", "win.settings")
        menu.append("About lookup-chat", "win.about")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu"))
        self.code_btn = icon_button("utilities-terminal-symbolic", "Continue in Claude Code (terminal)",
                                    self.on_code)
        self.code_btn.set_visible(bool(claude_path()))
        header.pack_end(self.code_btn)
        for name, callback in (("settings", self.show_settings), ("about", self.show_about)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_, cb=callback: cb())
            self.add_action(action)

        # ---- conversation (with an empty state until the first message) ----
        self.messages = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                                margin_start=16, margin_end=16, margin_top=14, margin_bottom=16)
        self.scroll = Gtk.ScrolledWindow(vexpand=True, child=self.messages,
                                         hscrollbar_policy=Gtk.PolicyType.NEVER)
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        from . import APP_ID
        empty = Adw.StatusPage(icon_name=APP_ID if theme.has_icon(APP_ID) else "accessories-dictionary-symbolic",
                               title="Look Up",
                               description="Type a word or a question below.\n"
                                           "Next time, select text anywhere first.",
                               css_classes=["compact"], vexpand=True)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        self.stack.add_named(empty, "empty")
        self.stack.add_named(self.scroll, "chat")

        # ---- quick actions, attachment and status, above the composer ----
        # Margin above keeps the chips clear of the chat's scroll-edge glow.
        self.chips = Gtk.Box(spacing=6, margin_start=16, margin_end=16, margin_top=10, margin_bottom=8)
        self.chips_revealer = Gtk.Revealer(child=self.chips,
                                           transition_type=Gtk.RevealerTransitionType.SLIDE_UP)
        self.attach_pic = Gtk.Image(pixel_size=36)
        attach = Gtk.Box(spacing=8, css_classes=["attachment"], halign=Gtk.Align.START,
                         margin_start=16, margin_bottom=6)
        attach.append(self.attach_pic)
        attach.append(Gtk.Label(label="Screenshot attached", css_classes=["caption"]))
        attach.append(icon_button("window-close-symbolic", "Remove", self.clear_attachment))
        self.attach_revealer = Gtk.Revealer(child=attach, transition_type=Gtk.RevealerTransitionType.SLIDE_UP)

        # Adw.Spinner needs libadwaita 1.6+; fall back to the GTK spinner.
        spinner = Adw.Spinner() if hasattr(Adw, "Spinner") else Gtk.Spinner(spinning=True)
        self.status = Gtk.Label(css_classes=["dim-label", "caption"], xalign=0, ellipsize=3)
        status_box = Gtk.Box(spacing=8, margin_start=22, margin_end=22, margin_top=8, margin_bottom=6)
        status_box.append(spinner)
        status_box.append(self.status)
        self.status_revealer = Gtk.Revealer(child=status_box,
                                            transition_type=Gtk.RevealerTransitionType.SLIDE_UP)

        # ---- composer ----
        shot_btn = icon_button("camera-photo-symbolic", "Ask about a screenshot", self.take_screenshot)
        self.entry = Gtk.Entry(hexpand=True, placeholder_text="Ask a follow-up…",
                               css_classes=["composer-entry"])
        self.entry.connect("activate", lambda e: self.send(e.get_text()))
        self.model_menu = Gtk.DropDown(
            enable_search=True, expression=Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"),
            css_classes=["model-menu"], tooltip_text="Choose the AI model", valign=Gtk.Align.CENTER)
        self.fill_model_menu(default)
        self.model_menu.connect("notify::selected", self.on_model_changed)
        self.send_btn = Gtk.Button(icon_name="go-up-symbolic", tooltip_text="Send (Enter)",
                                   css_classes=["suggested-action", "circular", "send"],
                                   valign=Gtk.Align.CENTER, sensitive=False)
        self.send_btn.connect("clicked", self.on_send_clicked)
        self.entry.connect("changed", lambda e: self.update_send())

        composer = Gtk.Box(spacing=2, css_classes=["composer"], margin_start=12, margin_end=12, margin_bottom=12)
        for w in (shot_btn, self.entry, self.model_menu, self.send_btn):
            composer.append(w)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for w in (self.stack, self.status_revealer, self.chips_revealer, self.attach_revealer, composer):
            box.append(w)
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(header)
        self.toasts = Adw.ToastOverlay(child=view)
        self.set_content(self.toasts)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)
        self.connect("close-request", self.on_close)
        self.refresh_local_models()
        self.warm_up()

        if mode == "selection":
            self.wait_for_selection()
        elif text:
            self.start(text, force_ai=(mode == "ask"))
        else:
            self.entry.set_placeholder_text("Ask anything…")
            self.entry.grab_focus()

    # ---- model menu -------------------------------------------------------------

    def fill_model_menu(self, selected):
        labels = []
        for pid, model in self.entries:
            name = self.providers[pid].name
            labels.append(f"{name} · {model}" if len(self.providers) > 1 or name != model else model)
        self._menu_updating = True
        self.model_menu.set_model(Gtk.StringList.new(labels + [SETUP_ITEM]))
        self.model_menu.set_selected(selected if self.entries else len(labels))
        self._menu_index = self.model_menu.get_selected()
        self._menu_updating = False

    def current(self):
        """The selected (Provider, model), or (None, None)."""
        i = self.model_menu.get_selected()
        if i >= len(self.entries):
            return None, None
        pid, model = self.entries[i]
        return self.providers[pid], model

    def on_model_changed(self, menu, _pspec):
        if self._menu_updating:
            return
        i = menu.get_selected()
        if i == len(self.entries):  # "Set up providers…"
            menu.set_selected(self._menu_index)
            self.show_settings()
            return
        self._menu_index = i
        pid, model = self.entries[i]
        cfg = config.load()  # remember the choice for next time
        if cfg.has_section(pid):
            cfg.set("general", "provider", pid)
            cfg.set(pid, "model", model)
            config.save(cfg)
        self.warm_up()

    def reload_providers(self):
        """After Settings changed: rebuild the menu, keeping the current choice if it still exists."""
        keep = self.entries[self._menu_index] if self._menu_index < len(self.entries) else None
        self.providers, self.entries, default = load_choices()
        self.fill_model_menu(self.entries.index(keep) if keep in self.entries else default)

    def refresh_local_models(self):
        """Local servers' model lists change (models pulled or deleted), so re-read them on open.

        Saves the fresh lists, and if a saved model is gone, switches that provider to another."""
        local = [p for p in self.providers.values() if archive.is_local(p)]

        def work():
            changed = {}
            for p in local:
                try:
                    models = p.list_models(timeout=3)
                except ProviderError:
                    continue  # server not running: keep what we have
                if models and models != p.models:
                    changed[p.pid] = models
            if changed:
                GLib.idle_add(apply, changed)

        def apply(changed):
            cfg = config.load()
            for pid, models in changed.items():
                if not cfg.has_section(pid):
                    continue
                cfg.set(pid, "models", ",".join(models))
                if cfg.get(pid, "model", fallback="") not in models:
                    debug(f"{pid}: saved model {cfg.get(pid, 'model', fallback='')!r} is gone")
                    cfg.set(pid, "model", self.providers[pid].default_model(models))
            config.save(cfg)
            self.reload_providers()
            return GLib.SOURCE_REMOVE

        if local:
            threading.Thread(target=work, daemon=True).start()

    def warm_up(self):
        """Preload a local model (and the personal profile, and the archive if it's a day old)."""
        provider, model = self.current()
        if not provider or not provider.is_ollama:
            return
        p = Provider(**{**provider.__dict__, "model": model})
        local = archive.is_local(p)

        def work():
            p.warm_up(archive.system_context() if local else "")
            if local and archive.enabled() and archive.stale() and archive.has_model():
                try:
                    archive.update()
                except Exception as e:
                    debug(f"archive update failed: {e}")

        threading.Thread(target=work, daemon=True).start()

    # ---- reading the selection ---------------------------------------------------------

    # On Wayland the compositor only offers the primary selection to the focused
    # window, so reading it before we have focus (common on a cold first launch)
    # returns nothing. Wait for focus, then if it's still empty, wait briefly for
    # the selection offer to arrive before giving up.

    def wait_for_selection(self):
        self._selection_done = False
        self._selection_retry = None
        self.set_busy("Reading the selection…")

        def on_active(*_):
            if self.is_active() and not self._selection_done:
                debug("window active, reading selection")
                self.disconnect(handler)
                self.read_selection()

        def fallback():
            # Sessions where we never become active (e.g. focus-stealing prevention).
            if not self._selection_done and self._selection_retry is None:
                debug("no focus after 1s, reading anyway")
                self.read_selection()
            return GLib.SOURCE_REMOVE

        handler = self.connect("notify::is-active", on_active)
        GLib.timeout_add(1000, fallback)

    def read_selection(self):
        self.get_display().get_primary_clipboard().read_text_async(None, self.on_selection)
        return GLib.SOURCE_REMOVE

    def on_selection(self, clipboard, result):
        if self._selection_done:
            return
        try:
            text = (clipboard.read_text_finish(result) or "").strip()
        except GLib.Error as e:
            debug(f"selection read failed: {e.message}")
            text = ""
        text = re.sub(r"\s+", " ", text)[:2000]
        debug(f"selection: {text[:60]!r}")
        if text:
            self.finish_selection()
            self.start(text)
        elif self._selection_retry is None:
            # Empty: listen for the selection to be offered to us, for up to 1.5s.
            self._selection_retry = clipboard.connect("changed", lambda c: self.read_selection())
            GLib.timeout_add(1500, self.give_up_selection)

    def give_up_selection(self):
        if not self._selection_done:
            debug("no selection after waiting")
            self.finish_selection()
            self.entry.set_placeholder_text("Nothing selected. Type a word or question…")
            self.entry.grab_focus()
        return GLib.SOURCE_REMOVE

    def finish_selection(self):
        self._selection_done = True
        if self._selection_retry:
            self.get_display().get_primary_clipboard().disconnect(self._selection_retry)
            self._selection_retry = 0
        self.set_status("")

    # ---- keyboard --------------------------------------------------------------

    def on_key(self, _ctrl, keyval, _code, state):
        ctrl = state & Gdk.ModifierType.CONTROL_MASK
        if keyval == Gdk.KEY_Escape:
            if self._job:
                self.stop()  # first Esc stops an answer, the next one closes
            else:
                self.close()
            return True
        if ctrl and keyval in (Gdk.KEY_n, Gdk.KEY_N):
            self.reset()
            return True
        if ctrl and keyval in (Gdk.KEY_h, Gdk.KEY_H):
            self.show_history()
            return True
        if ctrl and keyval == Gdk.KEY_comma:
            self.show_settings()
            return True
        return False

    # ---- conversation ----------------------------------------------------

    def start(self, text, force_ai=False):
        """First message: dictionary (and Wikipedia) for single words, otherwise the AI."""
        self._first_text = text
        self.title_widget.set_subtitle(text if len(text) < 60 else text[:57] + "…")
        self.entry.set_placeholder_text("Ask a follow-up…")
        self._first_row = self.add_bubble(Bubble("user", text))
        self._history.append({"role": "user", "content": text})
        if not force_ai and WORD_RE.match(text):
            self.lookup_word(text)
            return
        if not force_ai and len(text.split()) <= 6 and not text.rstrip().endswith("?"):
            self.fetch_wikipedia(text)  # shown above the AI's answer when it arrives
        self.ask_ai()

    def lookup_word(self, word):
        debug(f"dictionary + Wikipedia: {word!r}")
        self.set_busy(f"Looking up “{word}”…")

        def work():
            results = {}
            threads = [threading.Thread(target=lambda: results.__setitem__("dict", sources.dictionary(word))),
                       threading.Thread(target=lambda: results.__setitem__("wiki", sources.wikipedia(word)))]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            GLib.idle_add(self.show_word, word, results.get("dict"), results.get("wiki"))

        threading.Thread(target=work, daemon=True).start()

    def show_word(self, word, entry, wiki):
        debug(f"dictionary {'answered' if entry else 'had no entry'}, wikipedia {'answered' if wiki else 'no'}")
        self.set_status("")
        if not entry and not wiki:
            # Not in the dictionary or Wikipedia (jargon, a typo…): let the AI explain it.
            self.ask_ai()
            return GLib.SOURCE_REMOVE
        context = []
        if entry:
            d = sources.definition(entry, word)
            self.add_bubble(DefinitionCard(d, self.lookup_synonym), meta="Dictionary")
            context.append("Dictionary definition:\n" + sources.definition_text(d))
        if wiki:
            self.add_bubble(WikiCard(wiki), meta="Wikipedia")
            context.append(f"Wikipedia ({wiki['title']}): {wiki['extract']}")
        # The AI sees these as an earlier answer when you ask a follow-up.
        self._history.append({"role": "assistant", "content": "\n\n".join(context),
                              "meta": "Dictionary" if entry else "Wikipedia"})
        self.show_chips()
        self.save_history()
        self.entry.grab_focus()
        return GLib.SOURCE_REMOVE

    def fetch_wikipedia(self, text):
        def work():
            wiki = sources.wikipedia(text)
            if wiki:
                GLib.idle_add(self.insert_wiki, wiki)
        threading.Thread(target=work, daemon=True).start()

    def insert_wiki(self, wiki):
        if self._first_row and self._first_row.get_parent() is self.messages:
            card = self.wrap(WikiCard(wiki), meta="Wikipedia")
            self.messages.insert_child_after(card, self._first_row)
        return GLib.SOURCE_REMOVE

    def lookup_synonym(self, word):
        self.send_message(word, display=word, lookup=True)

    def send(self, text):
        text = text.strip()
        if self._job or not (text or self._images):
            return
        self.entry.set_text("")
        if not self._first_text and not self._images:
            self.start(text, force_ai=True)
            return
        self.send_message(text or SCREENSHOT_PROMPT)

    def send_message(self, text, display=None, lookup=False):
        """Add a user message (with any attached screenshot) and get an answer."""
        images, self._images = self._images, []
        self.attach_revealer.set_reveal_child(False)
        bubble = Bubble("user", display or text)
        if not self._first_text:
            self._first_text = text
            self.title_widget.set_subtitle(text if len(text) < 60 else text[:57] + "…")
            self._first_row = bubble
        self.add_bubble(bubble, meta="with a screenshot" if images else "")
        if self._history and self._history[-1]["role"] == "user":
            self._history.pop()  # an earlier question that failed; this one replaces it
        self._history.append({"role": "user", "content": text, **({"images": images} if images else {})})
        if lookup and WORD_RE.match(text):
            self.lookup_word(text)
        else:
            self.ask_ai()

    def on_send_clicked(self, _btn):
        if self._job:
            self.stop()
        else:
            self.send(self.entry.get_text())

    def update_send(self):
        busy = bool(self._job)
        self.send_btn.set_icon_name("media-playback-stop-symbolic" if busy else "go-up-symbolic")
        self.send_btn.set_tooltip_text("Stop (Esc)" if busy else "Send (Enter)")
        self.send_btn.set_sensitive(busy or bool(self.entry.get_text().strip()) or bool(self._images))

    def reset(self):
        self.stop()
        self._history, self._states, self._images = [], {}, []
        self._first_text, self._first_row, self._last_ai, self._history_id = "", None, None, None
        child = self.messages.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.messages.remove(child)
            child = nxt
        self.title_widget.set_subtitle("")
        self.set_status("")
        self.chips_revealer.set_reveal_child(False)
        self.attach_revealer.set_reveal_child(False)
        self.stack.set_visible_child_name("empty")
        self.entry.set_placeholder_text("Ask anything…")
        self.entry.grab_focus()
        self.update_send()

    def wrap(self, widget, meta=""):
        """Put a card in a row with a small caption under it, like a bubble."""
        if isinstance(widget, Bubble):
            if meta:
                widget.set_meta(meta)
            return widget
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        row.append(widget)
        if meta:
            row.append(Gtk.Label(label=meta, css_classes=["msg-meta"], xalign=0, margin_start=8))
        return row

    def add_bubble(self, widget, meta=""):
        row = self.wrap(widget, meta)
        self.messages.append(row)
        self.stack.set_visible_child_name("chat")
        GLib.idle_add(self.scroll_to_end)
        return row

    def scroll_to_end(self):
        adj = self.scroll.get_vadjustment()
        adj.set_value(adj.get_upper())
        return GLib.SOURCE_REMOVE

    # ---- quick actions -----------------------------------------------------------

    def show_chips(self):
        child = self.chips.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.chips.remove(child)
            child = nxt
        subject = self._first_text if len(self._first_text) < 80 else "that"
        lang = user_language()
        actions = [
            ("Explain simply", "Explain that more simply, as if I'm new to the topic."),
            ("Example", "Give me a concrete, everyday example."),
            ("Translate", f"Translate “{self._first_text}” into {lang}. If it's already in {lang}, "
                          "translate it into English instead. Just the translation and a one-line note."),
        ]
        if len(self._first_text.split()) > 25:
            actions.append(("Summarize", "Summarize that in two or three sentences."))
        else:
            actions.append(("Why it matters", f"Why does “{subject}” matter? Two or three sentences."))
        for label, prompt in actions:
            self.chips.append(chip(label, lambda p=prompt, label=label: self.quick_action(label, p)))
        self.chips_revealer.set_reveal_child(True)

    def quick_action(self, label, prompt):
        if not self._job:
            self.send_message(prompt, display=label)

    # ---- screenshot ------------------------------------------------------------------

    def take_screenshot(self):
        self.set_busy("Choose what to capture…")

        def got(png):
            self.set_status("")
            if not png:
                return
            self._images = [png]
            self.attach_pic.set_from_paintable(thumbnail(png))
            self.attach_revealer.set_reveal_child(True)
            GLib.timeout_add(250, self.scroll_to_end)  # after the attachment row slides in
            self.entry.set_placeholder_text("Ask about the screenshot (or just press Enter)…")
            self.update_send()
            self.present()
            self.entry.grab_focus()

        portal.screenshot(got)

    def clear_attachment(self):
        self._images = []
        self.attach_revealer.set_reveal_child(False)
        self.update_send()

    # ---- AI ----------------------------------------------------------------------

    def ask_ai(self):
        provider, model = self.current()
        if not provider:
            self.add_bubble(Bubble("error", "No AI provider is set up yet. Choose “Set up providers…” in "
                                            "the model menu, or open Settings from the ☰ menu."))
            self._history.pop()
            return
        debug(f"asking {provider.name} · {model}")
        self.set_busy(f"{provider.name} is thinking…")
        self._generation += 1
        gen, cancel = self._generation, threading.Event()
        self._job = (gen, cancel)
        self.update_send()
        bubble = Bubble("assistant", "", meta="")
        bubble.set_text("", streaming=True)
        self.add_bubble(bubble)
        history_now = list(self._history)
        state = self._states.get(provider.pid)
        call = Provider(**{**provider.__dict__, "model": model})
        pending = {"text": None}

        def on_text(text):  # worker thread: coalesce updates into one redraw per frame
            first = pending["text"] is None
            pending["text"] = text
            if first:
                GLib.idle_add(flush)

        def flush():
            text, pending["text"] = pending["text"], None
            if self._job and self._job[0] == gen and text is not None:
                self.set_status("")
                bubble.set_text(text, streaming=True)
                self.scroll_to_end()
            return GLib.SOURCE_REMOVE

        local = archive.is_local(call)

        def worker():
            try:
                # Personal context goes to local models only: the profile in the system
                # prompt, and relevant excerpts from past Claude Code chats before the question.
                extra, sent, notes = "", history_now, 0
                if local:
                    extra = archive.system_context()
                    question = history_now[-1]["content"]
                    if len(question.split()) < 6 and self._first_text and question != self._first_text:
                        question = f"{self._first_text}: {question}"  # short follow-ups need the topic
                    prefix, notes = archive.relevant_notes(question)
                    if notes:
                        sent = history_now[:-1] + [{**history_now[-1],
                                                    "content": prefix + history_now[-1]["content"]}]
                    debug(f"personal context: profile {'yes' if extra else 'no'}, {notes} excerpts")
                text, new_state = call.chat(sent, state, cancel, on_text, system_extra=extra)
                self._used_context = (bool(extra), notes)
                result = (text, new_state, None, False)
            except Cancelled as e:
                result = (getattr(e, "partial", ""), None, None, True)
            except ProviderError as e:
                result = (None, None, str(e), False)
            except Exception as e:  # never leave the spinner running
                result = (None, None, f"{type(e).__name__}: {e}", False)
            GLib.idle_add(self.on_ai_done, gen, bubble, provider, model, *result)

        threading.Thread(target=worker, daemon=True).start()

    def on_ai_done(self, gen, bubble, provider, model, text, state, error, stopped):
        debug(f"{provider.name} {'stopped' if stopped else 'failed: ' + error if error else 'answered'}")
        if gen != self._generation:
            return GLib.SOURCE_REMOVE  # superseded by a newer request
        self._job = None
        self.set_status("")
        self.update_send()
        label = model if provider.name == model else f"{provider.name} · {model}"
        if error:
            # The unanswered question stays last in the history, so "Try again" re-asks it.
            self.messages.remove(bubble)
            err = self.add_bubble(Bubble("error", f"{provider.name} didn't answer:\n\n{error}"), meta="Error")
            err.add_action("view-refresh-symbolic", "Try again (pick another model first if you like)",
                           lambda: self.retry(err))
            return GLib.SOURCE_REMOVE
        if stopped and not text:
            self.messages.remove(bubble)
            self._history.pop()
            return GLib.SOURCE_REMOVE
        bubble.set_text(text)
        profile_used, notes = getattr(self, "_used_context", (False, 0))
        if notes:
            label += f" · used {notes} past chat{'s' * (notes != 1)}"
        elif profile_used:
            label += " · knows your profile"
        meta = label + (" · stopped" if stopped else "")
        self._history.append({"role": "assistant", "content": text, "meta": meta})
        if state:
            self._states[provider.pid] = state
        bubble.set_meta(meta)
        if self._last_ai and self._last_ai is not bubble:
            self._last_ai.clear_actions()
            self._last_ai.add_action("edit-copy-symbolic", "Copy", lambda b=self._last_ai: self.copy_answer(b))
        bubble.add_action("edit-copy-symbolic", "Copy", lambda: self.copy_answer(bubble))
        bubble.add_action("view-refresh-symbolic", "Try again (pick another model first if you like)",
                          lambda: self.retry(bubble))
        self._last_ai = bubble
        self.show_chips()
        self.save_history()
        self.entry.grab_focus()
        return GLib.SOURCE_REMOVE

    def copy_answer(self, bubble):
        copy_text(self, markdown.to_plain(bubble.text))
        self.toasts.add_toast(Adw.Toast(title="Copied", timeout=1))

    def retry(self, bubble):
        """Ask the last question again with the model currently selected, replacing the answer."""
        if self._job:
            return
        if bubble.get_parent() is self.messages:
            self.messages.remove(bubble)
        if self._history and self._history[-1]["role"] == "assistant":
            self._history.pop()
        self._last_ai = None
        self.ask_ai()

    def stop(self):
        if self._job:
            self._job[1].set()
            self.set_busy("Stopping…")

    # ---- history -------------------------------------------------------------------

    def save_history(self):
        if self._first_text:
            self._history_id = history.save(self._history_id, self._first_text, self._history)

    def show_history(self):
        dialog = Adw.Dialog(title="Recent look-ups", content_width=460, content_height=520)
        entries = history.load()
        listbox = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE,
                              margin_start=12, margin_end=12, margin_top=6, margin_bottom=12,
                              valign=Gtk.Align.START)
        search = Gtk.SearchEntry(placeholder_text="Search", margin_start=12, margin_end=12, margin_top=6)

        def fill(query=""):
            listbox.remove_all()
            q = query.lower()
            shown = [e for e in entries if not q or q in e["title"].lower()
                     or any(q in m["content"].lower() for m in e["messages"])]
            if not shown:
                listbox.append(Adw.ActionRow(title="Nothing yet" if not entries else "No matches"))
            for e in shown[:100]:
                answer = next((m["content"] for m in e["messages"] if m["role"] == "assistant"), "")
                answer = markdown.to_plain(re.sub(r"^(Dictionary definition|Wikipedia \([^)]*\)):\s*", "", answer))
                row = Adw.ActionRow(title=GLib.markup_escape_text(e["title"][:80]), activatable=True,
                                    subtitle=GLib.markup_escape_text(
                                        f"{time_ago(e['time'])} · {answer[:90].replace(chr(10), ' ')}"))
                row.connect("activated", lambda _r, e=e: (dialog.close(), self.open_entry(e)))
                delete = Gtk.Button(icon_name="user-trash-symbolic", css_classes=["flat"],
                                    valign=Gtk.Align.CENTER, tooltip_text="Delete")
                delete.connect("clicked", lambda _b, e=e: (history.delete(e["id"]), entries.remove(e),
                                                           fill(search.get_text())))
                row.add_suffix(delete)
                listbox.append(row)

        search.connect("search-changed", lambda s: fill(s.get_text()))
        fill()
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(search)
        content.append(Gtk.ScrolledWindow(child=listbox, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        view = Adw.ToolbarView(content=content)
        view.add_top_bar(Adw.HeaderBar())
        if not history.enabled():
            view.add_bottom_bar(Gtk.Label(label="History is turned off in Settings.", css_classes=["dim-label"],
                                          margin_top=8, margin_bottom=8))
        dialog.set_child(view)
        dialog.present(self)

    def open_entry(self, entry):
        """Show a saved conversation and continue it."""
        self.reset()
        self._history_id = entry["id"]
        self._first_text = entry["title"]
        self.title_widget.set_subtitle(entry["title"][:60])
        for m in entry["messages"]:
            self._history.append({"role": m["role"], "content": m["content"], "meta": m.get("meta", "")})
            if m["role"] == "user":
                row = self.add_bubble(Bubble("user", m["content"]))
                self._first_row = self._first_row or row
            else:
                self._last_ai = self.add_bubble(Bubble("assistant", m["content"]), meta=m.get("meta", ""))
        self.show_chips()
        self.entry.set_placeholder_text("Ask a follow-up…")

    # ---- menus -----------------------------------------------------------------------

    def show_settings(self):
        SettingsDialog(on_changed=self.reload_providers).present(self)

    def show_about(self):
        Gtk.UriLauncher.new("https://github.com/jskrt/lookup-chat").launch(self, None, None)

    def on_code(self):
        cc = next((pid for pid, p in self.providers.items() if p.type == "claude-code"), None)
        session, seen = self._states.get(cc, (None, 0))
        if session and seen == len(self._history):
            terminal.claude_code(session=session)
        elif self._history:
            plain = [{"role": m["role"], "content": m["content"]} for m in self._history]
            terminal.claude_code(transcript(plain + [{"role": "user", "content": "Let's continue from here."}]))
        else:
            terminal.claude_code()
        self.close()

    # ---- helpers -----------------------------------------------------------------------

    def set_busy(self, msg):
        self.status.set_text(msg)
        self.status_revealer.set_reveal_child(True)

    def set_status(self, msg):
        if msg:
            self.status.set_text(msg)
        self.status_revealer.set_reveal_child(bool(msg))

    def on_close(self, _win):
        if self._job:
            self._job[1].set()
        return False


def run(text, mode, app_id):
    Gtk.Window.set_default_icon_name(app_id)
    app = Adw.Application(application_id=app_id, flags=Gio.ApplicationFlags.NON_UNIQUE)

    def on_activate(a):
        debug(f"app activated (mode {mode})")
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        LookupWindow(a, text, mode).present()

    app.connect("activate", on_activate)
    return app.run([sys.argv[0]])

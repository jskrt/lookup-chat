# SPDX-License-Identifier: MIT
"""The Look Up popup: a dictionary lookup that continues as a chat with the chosen AI model."""
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.parse
import urllib.request

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import config  # noqa: E402
from .providers import WORK_DIR, Provider, ProviderError, claude_path, transcript  # noqa: E402

DICT_URL = "https://api.dictionaryapi.dev/api/v2/entries/en/"
WORD_RE = re.compile(r"^[A-Za-z][A-Za-z'\-]{0,40}$")
SETUP_ITEM = "Set up providers…"
# How each supported terminal runs a command: argv prefix before the command.
TERMINALS = {
    "ptyxis": ["--new-window", "--"],
    "gnome-terminal": ["--"],
    "kgx": ["--"],
    "konsole": ["-e"],
    "xfce4-terminal": ["-x"],
    "alacritty": ["-e"],
    "kitty": [],
    "foot": [],
    "wezterm": ["start", "--"],
    "xterm": ["-e"],
}

CSS = """
/* chat bubbles */
.msg { padding: 9px 14px; border-radius: 18px; }
.msg-user { background: @accent_bg_color; color: @accent_fg_color; border-bottom-right-radius: 6px; }
.msg-assistant { background: alpha(currentColor, 0.07); border-bottom-left-radius: 6px; }
.msg-meta { font-size: 0.8em; opacity: 0.55; margin: 0 10px; }

/* composer: rounded bar holding the entry, model menu and send button */
.composer {
  background: alpha(currentColor, 0.06);
  border: 1px solid alpha(currentColor, 0.10);
  border-radius: 24px;
  padding: 4px 5px 4px 16px;
  transition: border-color 150ms, background 150ms;
}
.composer:focus-within { border-color: alpha(@accent_color, 0.6); background: alpha(currentColor, 0.04); }
entry.composer-entry, entry.composer-entry:focus-within {
  background: none; border: none; box-shadow: none; outline: none;
  padding-left: 0; min-height: 36px;
}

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
"""


# ---- helpers -----------------------------------------------------------------------

_T0 = time.monotonic()


def debug(msg):
    """LOOKUP_CHAT_DEBUG=1 prints timings to stderr; =/path/to/file appends them there."""
    dest = os.environ.get("LOOKUP_CHAT_DEBUG")
    if not dest:
        return
    line = f"lookup-chat[{os.getpid()}] +{(time.monotonic() - _T0) * 1000:.0f}ms: {msg}"
    if dest.startswith("/"):
        with open(dest, "a") as f:
            f.write(line + "\n")
    else:
        print(line, file=sys.stderr, flush=True)


def find_terminal():
    """Return (path, argv prefix) for the preferred or first installed terminal."""
    preferred = os.environ.get("LOOKUP_CHAT_TERMINAL")
    names = [preferred] if preferred else list(TERMINALS)
    for name in names:
        path = shutil.which(name)
        if path:
            return path, TERMINALS.get(os.path.basename(name), ["-e"])
    return None, None


def run_in_terminal(cmd, cwd=None):
    terminal, prefix = find_terminal()
    if not terminal:
        print("lookup-chat: no supported terminal found; set LOOKUP_CHAT_TERMINAL", file=sys.stderr)
        return False
    GLib.spawn_async([terminal, *prefix, *cmd], working_directory=cwd or GLib.get_home_dir())
    return True


def code_chat(text="", session=None):
    """Open a terminal running an interactive Claude Code chat."""
    claude = claude_path()
    if not claude:
        print("lookup-chat: Claude Code isn't installed", file=sys.stderr)
        return False
    cmd = [claude]
    if session:
        cmd += ["--resume", session]
    elif text:
        cmd.append(text)
    os.makedirs(WORK_DIR, exist_ok=True)
    # Resumed sessions live under the directory they were started in.
    return run_in_terminal(cmd, WORK_DIR if session else None)


def markdown_to_pango(text):
    """Escape text and turn the bits of Markdown models still use into Pango markup."""
    text = GLib.markup_escape_text(text.strip())
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"`([^`]+)`", r"<tt>\1</tt>", text)
    text = re.sub(r"(?m)^\s*[-*] ", "• ", text)
    text = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])", r"<i>\1</i>", text)
    text = re.sub(r"(?m)^#+\s*", "", text)
    return text


def definition_markup(word, entry):
    """Format a dictionaryapi.dev entry as (markup, plain text)."""
    title = entry.get("word", word)
    parts = [f"<span size='large' weight='bold'>{GLib.markup_escape_text(title)}</span>"]
    plain = [title]
    phonetic = entry.get("phonetic") or next(
        (p.get("text") for p in entry.get("phonetics", []) if p.get("text")), "")
    if phonetic:
        parts.append(f"<span alpha='70%'>{GLib.markup_escape_text(phonetic)}</span>")
        plain.append(phonetic)
    for meaning in entry.get("meanings", [])[:3]:
        pos = meaning.get("partOfSpeech", "")
        parts.append(f"\n<i>{GLib.markup_escape_text(pos)}</i>")
        plain.append(f"\n{pos}")
        for i, d in enumerate(meaning.get("definitions", [])[:3], 1):
            parts.append(f"{i}. {GLib.markup_escape_text(d.get('definition', ''))}")
            plain.append(f"{i}. {d.get('definition', '')}")
            if d.get("example"):
                parts.append(f"<span alpha='70%'>   “{GLib.markup_escape_text(d['example'])}”</span>")
        syn = meaning.get("synonyms", [])[:5]
        if syn:
            parts.append(f"<span alpha='70%'>Synonyms: {GLib.markup_escape_text(', '.join(syn))}</span>")
    return "\n".join(parts), "\n".join(plain)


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
    entries, default = [], 0
    for pid, p in providers.items():
        models = p.models or [p.model]
        if p.model and p.model not in models:
            models = [p.model, *models]
        for m in models:
            if (pid == override or (not override and not entries)) and m == p.model:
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
        super().__init__(application=app, title="Look Up", default_width=600, default_height=560)
        self._history = []          # [{"role", "content"}] shared by every provider
        self._states = {}           # provider id -> backend state (Claude Code session)
        self._job = None            # (generation, cancel Event) of the running request
        self._generation = 0
        self._first_text = ""
        self._last_answer = ""
        self.providers, self.entries, default = load_choices()

        # ---- header ----
        header = Adw.HeaderBar(title_widget=Adw.WindowTitle(title="Look Up"))
        self.title_widget = header.get_title_widget()
        new_btn = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="New chat")
        new_btn.connect("clicked", lambda b: self.reset())
        header.pack_start(new_btn)
        menu_box = Gtk.Box(spacing=4)
        copy_btn = Gtk.Button(icon_name="edit-copy-symbolic", tooltip_text="Copy last answer")
        copy_btn.connect("clicked", self.on_copy)
        wiki_btn = Gtk.Button(icon_name="web-browser-symbolic", tooltip_text="Search Wikipedia")
        wiki_btn.connect("clicked", self.on_wiki)
        self.code_btn = Gtk.Button(icon_name="utilities-terminal-symbolic",
                                   tooltip_text="Continue in Claude Code (terminal)",
                                   visible=bool(claude_path()))
        self.code_btn.connect("clicked", self.on_code)
        for b in (copy_btn, wiki_btn, self.code_btn):
            menu_box.append(b)
        header.pack_end(menu_box)

        # ---- conversation (with an empty state until the first message) ----
        self.messages = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                                margin_start=16, margin_end=16, margin_top=14, margin_bottom=8)
        self.scroll = Gtk.ScrolledWindow(vexpand=True, child=self.messages,
                                         hscrollbar_policy=Gtk.PolicyType.NEVER)
        empty = Adw.StatusPage(icon_name="accessories-dictionary-symbolic", title="Look Up",
                               description="Type a word or a question below.\n"
                                           "Next time, select text anywhere first.",
                               css_classes=["compact"], vexpand=True)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        self.stack.add_named(empty, "empty")
        self.stack.add_named(self.scroll, "chat")

        # ---- status: only shown while something is loading ----
        # Adw.Spinner needs libadwaita 1.6+; fall back to the GTK spinner.
        self.spinner = Adw.Spinner() if hasattr(Adw, "Spinner") else Gtk.Spinner(spinning=True)
        self.status = Gtk.Label(css_classes=["dim-label", "caption"], xalign=0,
                                ellipsize=3)  # Pango.EllipsizeMode.END
        status_box = Gtk.Box(spacing=8, margin_start=22, margin_end=22, margin_bottom=6)
        status_box.append(self.spinner)
        status_box.append(self.status)
        self.status_revealer = Gtk.Revealer(child=status_box,
                                            transition_type=Gtk.RevealerTransitionType.SLIDE_UP)

        # ---- composer: one rounded bar with the entry, model menu and send button ----
        self.entry = Gtk.Entry(hexpand=True, placeholder_text="Ask a follow-up…",
                               css_classes=["composer-entry"])
        self.entry.connect("activate", lambda e: self.send(e.get_text()))

        labels = [self.entry_label(e) for e in self.entries] + [SETUP_ITEM]
        self.model_menu = Gtk.DropDown(
            model=Gtk.StringList.new(labels), enable_search=len(labels) > 12,
            expression=Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"),
            css_classes=["model-menu"], tooltip_text="Choose the AI model", valign=Gtk.Align.CENTER)
        self.model_menu.set_selected(default if self.entries else len(labels) - 1)
        self._menu_index = self.model_menu.get_selected()
        self.model_menu.connect("notify::selected", self.on_model_changed)

        self.send_btn = Gtk.Button(icon_name="go-up-symbolic", tooltip_text="Send (Enter)",
                                   css_classes=["suggested-action", "circular", "send"],
                                   valign=Gtk.Align.CENTER, sensitive=False)
        self.send_btn.connect("clicked", lambda b: self.send(self.entry.get_text()))
        self.entry.connect("changed", lambda e: self.send_btn.set_sensitive(bool(e.get_text().strip())))

        composer = Gtk.Box(spacing=4, css_classes=["composer"],
                           margin_start=12, margin_end=12, margin_bottom=12)
        composer.append(self.entry)
        composer.append(self.model_menu)
        composer.append(self.send_btn)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.stack)
        box.append(self.status_revealer)
        box.append(composer)
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(header)
        self.set_content(view)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)
        self.connect("close-request", self.on_close)

        if mode == "selection":
            # The primary selection is readable once our window has focus.
            self.wait_for_selection()
        elif text:
            self.start(text, force_ai=(mode == "ask"))
        else:
            self.entry.set_placeholder_text("Ask anything…")
            self.entry.grab_focus()

    # ---- model menu -------------------------------------------------------------

    def entry_label(self, entry):
        pid, model = entry
        name = self.providers[pid].name
        return f"{name} · {model}" if len(self.providers) > 1 or name != model else model

    def current(self):
        """The selected (Provider, model), or (None, None)."""
        i = self.model_menu.get_selected()
        if i >= len(self.entries):
            return None, None
        pid, model = self.entries[i]
        return self.providers[pid], model

    def on_model_changed(self, menu, _pspec):
        i = menu.get_selected()
        if i == len(self.entries):  # "Set up providers…"
            run_in_terminal([sys.argv[0], "--setup"])
            menu.set_selected(self._menu_index)
            return
        self._menu_index = i
        # Remember the choice for next time.
        pid, model = self.entries[i]
        cfg = config.load()
        if cfg.has_section(pid):
            cfg.set("general", "provider", pid)
            cfg.set(pid, "model", model)
            config.save(cfg)

    # ---- input -----------------------------------------------------------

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
            changed = clipboard.connect("changed", lambda c: self.read_selection())
            self._selection_retry = changed
            GLib.timeout_add(1500, self.give_up_selection)

    def give_up_selection(self):
        if not self._selection_done:
            debug("no selection after waiting")
            self.finish_selection()
            self.set_status("")
            self.entry.set_placeholder_text("Nothing selected. Type a word or question…")
            self.entry.grab_focus()
        return GLib.SOURCE_REMOVE

    def finish_selection(self):
        self._selection_done = True
        if self._selection_retry:
            self.get_display().get_primary_clipboard().disconnect(self._selection_retry)
            self._selection_retry = 0
        self.set_status("")

    def on_key(self, _ctrl, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    # ---- conversation ----------------------------------------------------

    def start(self, text, force_ai=False):
        """First message: a dictionary lookup for single words, otherwise the AI."""
        self._first_text = text
        self.title_widget.set_subtitle(text if len(text) < 60 else text[:57] + "…")
        self.entry.set_placeholder_text("Ask a follow-up…")
        self.add_message("user", GLib.markup_escape_text(text))
        self._history.append({"role": "user", "content": text})
        if not force_ai and WORD_RE.match(text):
            self.define(text)
        else:
            self.ask_ai()

    def send(self, text):
        text = text.strip()
        if not text or self._job:
            return
        self.entry.set_text("")
        if not self._first_text:
            self.start(text, force_ai=True)
            return
        self.add_message("user", GLib.markup_escape_text(text))
        self._history.append({"role": "user", "content": text})
        self.ask_ai()

    def reset(self):
        self.cancel()
        self._history, self._states = [], {}
        self._first_text = self._last_answer = ""
        child = self.messages.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.messages.remove(child)
            child = nxt
        self.title_widget.set_subtitle("")
        self.set_status("")
        self.stack.set_visible_child_name("empty")
        self.entry.set_placeholder_text("Ask anything…")
        self.entry.grab_focus()

    def add_message(self, role, markup, meta=None):
        label = Gtk.Label(label=markup, use_markup=True, wrap=True, selectable=True,
                          xalign=0, max_width_chars=60,
                          css_classes=["msg", f"msg-{role}"])
        label.set_halign(Gtk.Align.END if role == "user" else Gtk.Align.START)
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        row.append(label)
        if meta:
            m = Gtk.Label(label=meta, css_classes=["msg-meta"], xalign=0)
            m.set_halign(Gtk.Align.START)
            row.append(m)
        self.messages.append(row)
        self.stack.set_visible_child_name("chat")
        # Scroll to the bottom once the new row has been laid out.
        GLib.idle_add(self.scroll_to_end)

    def scroll_to_end(self):
        adj = self.scroll.get_vadjustment()
        adj.set_value(adj.get_upper())
        return GLib.SOURCE_REMOVE

    # ---- dictionary ----------------------------------------------------------

    def define(self, word):
        debug(f"dictionary lookup: {word!r}")
        self.set_busy(f"Looking up “{word}”…")
        url = DICT_URL + urllib.parse.quote(word.lower())

        def worker():
            try:
                # The API rejects Python's default User-Agent with 403.
                req = urllib.request.Request(url, headers={"User-Agent": "lookup-chat"})
                with urllib.request.urlopen(req, timeout=6) as r:
                    data = json.load(r)
            except Exception:
                data = None
            GLib.idle_add(self.show_definition, word, data)

        threading.Thread(target=worker, daemon=True).start()

    def show_definition(self, word, data):
        debug(f"dictionary {'answered' if data else 'had no entry'}")
        if not data or not isinstance(data, list):
            # Not in the dictionary (a name, jargon, a typo…): let the AI explain it.
            self.ask_ai()
            return GLib.SOURCE_REMOVE
        markup, plain = definition_markup(word, data[0])
        # The AI sees the definition as an earlier answer when you ask a follow-up.
        self._history.append({"role": "assistant", "content": f"Dictionary definition:\n{plain}"})
        self._last_answer = plain
        self.set_status("")
        self.add_message("assistant", markup, meta="Dictionary · ask a follow-up to bring in the AI")
        self.entry.grab_focus()
        return GLib.SOURCE_REMOVE

    # ---- AI ----------------------------------------------------------------------

    def ask_ai(self):
        self.cancel()
        provider, model = self.current()
        if not provider:
            self.show_error("No AI provider is set up yet. Choose “Set up providers…” in the menu at the "
                            "bottom right, or run `lookup-chat --setup` in a terminal.")
            self._history.pop()
            return
        debug(f"asking {provider.name} · {model}")
        self.set_busy(f"{provider.name} is thinking…")
        self._generation += 1
        cancel = threading.Event()
        self._job = (self._generation, cancel)
        history = list(self._history)
        state = self._states.get(provider.pid)
        call = Provider(**{**provider.__dict__, "model": model})

        def worker(gen):
            try:
                text, new_state = call.chat(history, state, cancel)
                result = (text, new_state, None)
            except ProviderError as e:
                result = (None, None, str(e))
            except Exception as e:  # never leave the spinner running
                result = (None, None, f"{type(e).__name__}: {e}")
            GLib.idle_add(self.on_ai_done, gen, provider, model, *result)

        threading.Thread(target=worker, args=(self._generation,), daemon=True).start()

    def on_ai_done(self, gen, provider, model, text, state, error):
        debug(f"{provider.name} {'failed: ' + error if error else 'answered'}")
        if not self._job or self._job[0] != gen:
            return GLib.SOURCE_REMOVE  # cancelled or superseded
        self._job = None
        if error:
            self._history.pop()  # let the user retry the same question
            self.show_error(f"{provider.name} didn't answer:\n{error}")
            return GLib.SOURCE_REMOVE
        self._history.append({"role": "assistant", "content": text})
        if state:
            self._states[provider.pid] = state
        self._last_answer = text
        self.set_status("")
        meta = model if provider.name == model else f"{provider.name} · {model}"
        self.add_message("assistant", markdown_to_pango(text), meta=meta)
        self.entry.grab_focus()
        return GLib.SOURCE_REMOVE

    def show_error(self, msg):
        self.set_status("")
        self.add_message("assistant", f"<tt>{GLib.markup_escape_text(msg)}</tt>", meta="Error")

    # ---- UI helpers --------------------------------------------------------

    def set_busy(self, msg):
        self.status.set_text(msg)
        self.status_revealer.set_reveal_child(True)

    def set_status(self, msg):
        if msg:
            self.status.set_text(msg)
        self.status_revealer.set_reveal_child(bool(msg))

    def cancel(self):
        if self._job:
            self._job[1].set()
            self._job = None
            self.set_status("")

    def on_copy(self, _btn):
        if self._last_answer:
            self.get_display().get_clipboard().set(self._last_answer)

    def on_wiki(self, _btn):
        q = urllib.parse.quote(self._first_text or self.entry.get_text().strip())
        Gtk.UriLauncher.new(f"https://en.wikipedia.org/wiki/Special:Search?search={q}").launch(self, None, None)

    def on_code(self, _btn):
        cc = next((pid for pid, p in self.providers.items() if p.type == "claude-code"), None)
        session, seen = self._states.get(cc, (None, 0))
        if session and seen == len(self._history):
            code_chat(session=session)
        elif self._history:
            code_chat(transcript(self._history + [{"role": "user", "content": "Let's continue from here."}]))
        else:
            code_chat()
        self.close()

    def on_close(self, _win):
        self.cancel()
        return False


def run(text, mode, app_id):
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

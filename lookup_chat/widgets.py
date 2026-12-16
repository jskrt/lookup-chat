# SPDX-License-Identifier: MIT
"""Building blocks of the popup: chat bubbles, code blocks and reference cards."""
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from . import markdown, sources  # noqa: E402

CSS = """
/* chat bubbles */
.msg { padding: 9px 14px; border-radius: 18px; }
.msg-user { background: @accent_bg_color; color: @accent_fg_color; border-bottom-right-radius: 6px; }
.msg-user label { color: @accent_fg_color; }
.msg-assistant { background: alpha(currentColor, 0.07); border-bottom-left-radius: 6px; }
.msg-error { background: alpha(@error_color, 0.12); border-bottom-left-radius: 6px; }
.msg-meta { font-size: 0.8em; opacity: 0.55; }
.msg-actions button { min-height: 22px; min-width: 22px; padding: 0 4px; opacity: 0.6; }
.msg-actions button:hover { opacity: 1; }
.cursor { opacity: 0.5; }

/* code blocks inside answers */
.code-block { background: alpha(currentColor, 0.08); border-radius: 10px; }
.code-block label { font-family: monospace; font-size: 0.92em; padding: 8px 10px; }
.code-lang { font-size: 0.75em; opacity: 0.55; padding: 4px 10px 0 10px; }

/* reference cards */
.card-title { font-size: 1.35em; font-weight: bold; }
.phonetic { opacity: 0.7; }
.pos { font-style: italic; opacity: 0.75; margin-top: 6px; }
.example { opacity: 0.65; font-style: italic; }
.wiki-title { font-weight: bold; }
.source-label { font-size: 0.75em; font-weight: bold; letter-spacing: 1px; opacity: 0.5; }
.thumb { border-radius: 8px; }
button.wiki-link { padding: 2px 0; min-height: 0; margin-top: 2px; }

/* pill buttons: synonyms and quick actions */
button.chip { min-height: 26px; padding: 0 11px; border-radius: 13px; font-weight: normal;
              font-size: 0.9em; background: alpha(currentColor, 0.07); }
button.chip:hover { background: alpha(currentColor, 0.14); }
"""


def _label(markup="", **kw):
    kw.setdefault("xalign", 0)
    kw.setdefault("wrap", True)
    kw.setdefault("wrap_mode", Pango.WrapMode.WORD_CHAR)
    kw.setdefault("selectable", True)
    lbl = Gtk.Label(**kw)
    lbl.set_markup(markup)
    return lbl


def icon_button(icon, tooltip, callback, css=None):
    b = Gtk.Button(icon_name=icon, tooltip_text=tooltip, css_classes=["flat", *(css or [])],
                   valign=Gtk.Align.CENTER)
    b.connect("clicked", lambda *_: callback())
    return b


def chip(text, callback, tooltip=None):
    b = Gtk.Button(label=text, css_classes=["chip"], tooltip_text=tooltip)
    b.connect("clicked", lambda *_: callback())
    return b


def copy_text(widget, text):
    widget.get_display().get_clipboard().set(text)


class CodeBlock(Gtk.Box):
    def __init__(self, code, lang):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["code-block"])
        top = Gtk.Box()
        top.append(Gtk.Label(label=lang or "code", css_classes=["code-lang"], hexpand=True, xalign=0))
        top.append(icon_button("edit-copy-symbolic", "Copy code", lambda: copy_text(self, code)))
        self.append(top)
        lbl = Gtk.Label(label=code, xalign=0, selectable=True, wrap=True,
                        wrap_mode=Pango.WrapMode.CHAR)
        self.append(lbl)


class Bubble(Gtk.Box):
    """One message. Assistant bubbles render Markdown and can be updated while streaming."""

    def __init__(self, role, text="", meta="", markup=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.role = role
        self.text = text
        css = {"user": "msg-user", "assistant": "msg-assistant", "error": "msg-error"}[role]
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, css_classes=["msg", css],
                            halign=Gtk.Align.END if role == "user" else Gtk.Align.START)
        self.append(self.body)
        self.footer = Gtk.Box(spacing=2, css_classes=["msg-actions"], margin_start=8,
                              halign=Gtk.Align.START, visible=False)
        self.meta = Gtk.Label(css_classes=["msg-meta"], xalign=0, margin_end=6)
        self.footer.append(self.meta)
        self._actions = []
        self.append(self.footer)
        if markup is not None:
            self.body.append(_label(markup, max_width_chars=60))
        elif role == "user":
            self.body.append(_label(GLib.markup_escape_text(text), max_width_chars=60))
        else:
            self.set_text(text)
        self.set_meta(meta)

    def set_text(self, text, streaming=False):
        """Replace the bubble's content with rendered Markdown."""
        self.text = text
        child = self.body.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.body.remove(child)
            child = nxt
        if not text and streaming:
            self.body.append(Gtk.Label(label="…", css_classes=["cursor"], xalign=0))
            return
        for kind, *rest in markdown.render(text):
            if kind == "code":
                self.body.append(CodeBlock(rest[0], rest[1]))
            elif rest[0]:
                lbl = _label(rest[0] + (" <span alpha='50%'>▍</span>" if streaming else ""),
                             max_width_chars=60)
                lbl.connect("activate-link", lambda _l, uri: (Gtk.UriLauncher.new(uri).launch(
                    _l.get_root(), None, None), True)[1])
                self.body.append(lbl)

    def set_meta(self, meta):
        self.meta.set_text(meta)
        self.footer.set_visible(bool(meta or self._actions))

    def add_action(self, icon, tooltip, callback):
        button = icon_button(icon, tooltip, callback)
        self._actions.append(button)
        self.footer.append(button)
        self.footer.set_visible(True)

    def clear_actions(self):
        for button in self._actions:
            self.footer.remove(button)
        self._actions = []
        self.footer.set_visible(bool(self.meta.get_text()))


class DefinitionCard(Gtk.Box):
    """Dictionary entry: word, pronunciation (▶), meanings with examples, synonym chips."""

    def __init__(self, d, on_synonym):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=3, css_classes=["msg", "msg-assistant"],
                         halign=Gtk.Align.START)
        self._d = d
        head = Gtk.Box(spacing=8)
        head.append(Gtk.Label(label=d["word"], css_classes=["card-title"], selectable=True))
        if d["phonetic"]:
            head.append(Gtk.Label(label=d["phonetic"], css_classes=["phonetic"], selectable=True))
        self.play = icon_button("media-playback-start-symbolic", "Hear it", self.on_play)
        head.append(self.play)
        self.append(head)
        for m in d["meanings"]:
            self.append(Gtk.Label(label=m["pos"], css_classes=["pos"], xalign=0))
            for i, (text, example) in enumerate(m["defs"], 1):
                self.append(_label(f"{i}. {GLib.markup_escape_text(text)}", max_width_chars=58))
                if example:
                    self.append(_label(f"“{GLib.markup_escape_text(example)}”", css_classes=["example"],
                                       max_width_chars=58, margin_start=16))
            # Rows of three plain boxes rather than a FlowBox: FlowBox sizes differently
            # across GTK versions and could overflow the card.
            syns = m["synonyms"]
            for i in range(0, len(syns), 3):
                row = Gtk.Box(spacing=4, margin_top=4 if i == 0 else 0, halign=Gtk.Align.START)
                for s in syns[i:i + 3]:
                    row.append(chip(s, lambda s=s: on_synonym(s), f"Look up “{s}”"))
                self.append(row)

    def on_play(self):
        self.play.set_sensitive(False)

        def work():
            path = sources.pronunciation(self._d["word"], self._d["audio"])
            GLib.idle_add(self._play_file, path)

        threading.Thread(target=work, daemon=True).start()

    def _play_file(self, path):
        self.play.set_sensitive(True)
        if path:
            self._media = Gtk.MediaFile.new_for_filename(path)  # keep a reference while playing
            self._media.play()
        else:
            # No recording: let the desktop's speech synthesizer say it.
            try:
                GLib.spawn_async(["spd-say", "-l", "en", self._d["word"]], flags=GLib.SpawnFlags.SEARCH_PATH)
            except GLib.Error:
                self.play.set_tooltip_text("No pronunciation available")
        return GLib.SOURCE_REMOVE


class WikiCard(Gtk.Box):
    """Wikipedia summary with thumbnail and a link to the article."""

    def __init__(self, w):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["msg", "msg-assistant"],
                         halign=Gtk.Align.START)
        self.append(Gtk.Label(label="WIKIPEDIA", css_classes=["source-label"], xalign=0))
        row = Gtk.Box(spacing=10)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        text.append(Gtk.Label(label=w["title"], css_classes=["wiki-title"], xalign=0, selectable=True))
        extract = w["extract"]
        if len(extract) > 420:  # keep it to a few sentences
            cut = extract.rfind(". ", 0, 420)
            extract = extract[:cut + 1] if cut > 120 else extract[:420] + "…"
        text.append(_label(GLib.markup_escape_text(extract), max_width_chars=50))
        if w["url"]:
            text.append(Gtk.LinkButton(uri=w["url"], label="Read on Wikipedia", halign=Gtk.Align.START,
                                       css_classes=["flat", "wiki-link"]))
        row.append(text)
        self.thumb = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, css_classes=["thumb"],
                                 width_request=84, height_request=84, valign=Gtk.Align.START, visible=False)
        row.append(self.thumb)
        self.append(row)
        if w["thumbnail"]:
            threading.Thread(target=lambda: GLib.idle_add(self._show_thumb, sources.download(w["thumbnail"])),
                             daemon=True).start()

    def _show_thumb(self, path):
        if path:
            try:
                self.thumb.set_paintable(Gdk.Texture.new_from_filename(path))
                self.thumb.set_visible(True)
            except GLib.Error:
                pass
        return GLib.SOURCE_REMOVE

#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Render the README screenshot and GIF from a live lookup-chat session.

Opens the real popup, runs a dictionary lookup and a Claude follow-up (needs
network and a logged-in Claude Code), renders the window to frames with GTK,
then composes docs/screenshot.png and docs/demo.gif with Pillow.

  python3 scripts/render-demo.py
"""
import importlib.machinery
import importlib.util
import os
import sys
import tempfile

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gtk  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, "docs")
WORD = "serendipity"
FOLLOW_UP = "Use it in a sentence about debugging"

loader = importlib.machinery.SourceFileLoader("lookup_chat", os.path.join(ROOT, "lookup-chat"))
spec = importlib.util.spec_from_loader("lookup_chat", loader)
lc = importlib.util.module_from_spec(spec)
loader.exec_module(lc)

frames = []  # (png path, duration ms)
tmp = tempfile.mkdtemp(prefix="lookup-chat-demo-")


def capture(win, duration):
    w, h = win.get_width(), win.get_height()
    snap = Gtk.Snapshot()
    Gtk.WidgetPaintable.new(win).snapshot(snap, w, h)
    texture = win.get_renderer().render_texture(snap.to_node(), Graphene.Rect().init(0, 0, w, h))
    path = os.path.join(tmp, f"{len(frames):03d}.png")
    texture.save_to_png(path)
    frames.append((path, duration))


def run_script(win, app):
    """Drive the window through the demo as a generator of wait conditions."""
    yield 400
    capture(win, 900)                                  # empty popup
    win.start(WORD)
    yield 30
    capture(win, 600)                                  # "Looking up…"
    yield lambda: not win.spinner.get_visible()
    yield 200
    capture(win, 2200)                                 # dictionary answer
    for i in range(0, len(FOLLOW_UP) + 1, 3):          # typing the follow-up
        win.entry.set_text(FOLLOW_UP[:i])
        win.entry.set_position(-1)
        yield 40
        capture(win, 70)
    win.entry.set_text(FOLLOW_UP)
    yield 40
    capture(win, 500)
    win.send(FOLLOW_UP)
    yield 150
    capture(win, 900)                                  # "Claude is thinking…"
    yield lambda: not win.spinner.get_visible()
    yield 300
    capture(win, 4000)                                 # Claude's answer
    app.quit()


def step(gen, win):
    try:
        cond = next(gen)
    except StopIteration:
        return
    if callable(cond):
        def poll():
            if cond():
                step(gen, win)
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE
        GLib.timeout_add(100, poll)
    else:
        GLib.timeout_add(cond, lambda: step(gen, win) or GLib.SOURCE_REMOVE)


def on_activate(app):
    provider = Gtk.CssProvider()
    provider.load_from_string(lc.CSS)
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    win = lc.LookupWindow(app, "", "chat")
    win.set_default_size(600, 600)
    win.present()
    step(run_script(win, app), win)


def compose(path, pad=48, radius=14):
    """Window frame → rounded corners + soft shadow on a gradient backdrop."""
    win = Image.open(path).convert("RGBA")
    w, h = win.size
    mask = Image.new("L", win.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius, fill=255)
    win.putalpha(mask)

    size = (w + 2 * pad, h + 2 * pad)
    bg = Image.new("RGBA", size)
    top, bottom = (58, 63, 94), (28, 30, 46)
    draw = ImageDraw.Draw(bg)
    for y in range(size[1]):
        t = y / (size[1] - 1)
        draw.line([(0, y), (size[0], y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,))
    shadow = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((pad, pad + 10, pad + w, pad + h + 10), radius, fill=(0, 0, 0, 150))
    bg = Image.alpha_composite(bg, shadow.filter(ImageFilter.GaussianBlur(18)))
    bg.alpha_composite(win, (pad, pad))
    return bg.convert("RGB")


def main():
    app = Adw.Application(application_id=lc.APP_ID + ".Demo", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.connect("activate", on_activate)
    app.run([sys.argv[0]])
    if not frames:
        sys.exit("no frames captured")

    os.makedirs(DOCS, exist_ok=True)
    images = [compose(p) for p, _ in frames]
    images[-1].save(os.path.join(DOCS, "screenshot.png"), optimize=True)
    palette = images[-1].quantize(colors=128, method=Image.Quantize.MEDIANCUT)
    gif = [im.quantize(palette=palette, dither=Image.Dither.NONE) for im in images]
    gif[0].save(os.path.join(DOCS, "demo.gif"), save_all=True, append_images=gif[1:],
                duration=[d for _, d in frames], loop=0, optimize=True, disposal=1)
    print(f"wrote docs/screenshot.png and docs/demo.gif ({len(frames)} frames)")


if __name__ == "__main__":
    main()

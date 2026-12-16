# SPDX-License-Identifier: MIT
"""Take a screenshot through the desktop portal (works on GNOME/KDE Wayland and X11).

The portal shows the desktop's own screenshot UI, so the user picks the area or
window. Asynchronous: screenshot(callback) calls callback(png_bytes), or
callback(None) if cancelled or unavailable.
"""
import os
import random
import time

from gi.repository import Gio, GLib

BUS = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"


def screenshot(callback, interactive=True):
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error:
        callback(None)
        return
    token = f"lookupchat{random.randint(0, 1 << 30)}"
    sender = bus.get_unique_name().lstrip(":").replace(".", "_")
    request_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

    def on_response(_conn, _sender, _path, _iface, _signal, params):
        bus.signal_unsubscribe(sub)
        code, results = params.unpack()
        uri = results.get("uri") if code == 0 else None
        if not uri:
            callback(None)
            return
        path = Gio.File.new_for_uri(uri).get_path()
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            data = None
        else:
            # The portal saves the shot into the user's Pictures folder; it was only for
            # this question, so remove it (only if it's the fresh file we just got).
            try:
                if time.time() - os.path.getmtime(path) < 120:
                    os.remove(path)
            except OSError:
                pass
        callback(data)

    # Subscribe before calling so the Response can't be missed.
    sub = bus.signal_subscribe(BUS, "org.freedesktop.portal.Request", "Response", request_path,
                               None, Gio.DBusSignalFlags.NO_MATCH_RULE, on_response)
    options = {"handle_token": GLib.Variant("s", token), "interactive": GLib.Variant("b", interactive)}

    def on_called(conn, result):
        try:
            conn.call_finish(result)
        except GLib.Error:
            bus.signal_unsubscribe(sub)
            callback(None)

    bus.call(BUS, PATH, "org.freedesktop.portal.Screenshot", "Screenshot",
             GLib.Variant("(sa{sv})", ("", options)), None, Gio.DBusCallFlags.NONE, -1, None, on_called)

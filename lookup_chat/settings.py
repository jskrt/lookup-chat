# SPDX-License-Identifier: MIT
"""The Settings window: AI providers and models, keyboard shortcut, history, terminal."""
import os
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import VERSION, archive, config, history, terminal  # noqa: E402
from .providers import PRESETS, Provider, ProviderError, detect  # noqa: E402

KEYS_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
KEY_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/lookup-chat/"


def in_thread(work, done):
    """Run work() in a thread and done(result, error) back on the main loop."""
    def run():
        try:
            result, error = work(), None
        except ProviderError as e:
            result, error = None, str(e)
        except Exception as e:
            result, error = None, f"{type(e).__name__}: {e}"
        GLib.idle_add(lambda: done(result, error) and False)
    threading.Thread(target=run, daemon=True).start()


def shortcut_settings():
    """Gio.Settings for our GNOME custom shortcut, if GNOME and the installer created it."""
    source = Gio.SettingsSchemaSource.get_default()
    if not source or not source.lookup(KEYS_SCHEMA, True):
        return None
    if KEY_PATH not in Gio.Settings.new(KEYS_SCHEMA).get_strv("custom-keybindings"):
        return None
    return Gio.Settings.new_with_path(KEYS_SCHEMA + ".custom-keybinding", KEY_PATH)


class SettingsDialog(Adw.PreferencesDialog):
    def __init__(self, on_changed=None):
        super().__init__(title="Settings", search_enabled=False, content_width=560, content_height=640)
        self.on_changed = on_changed or (lambda: None)
        self.found = []

        ai = Adw.PreferencesPage(title="AI", icon_name="user-available-symbolic")  # a speech bubble
        self.configured = Adw.PreferencesGroup(
            title="Your providers", description="The model menu in the popup lists all of these.")
        self.available = Adw.PreferencesGroup(title="Add a provider")
        ai.add(self.configured)
        ai.add(self.available)
        self.add(ai)
        self.add(self.general_page())
        self.refresh()
        in_thread(detect, self.on_detected)

    # ---- AI page -----------------------------------------------------------------

    def refresh(self):
        self.refresh_configured()
        self.refresh_available()

    def _clear(self, group):
        for row in getattr(group, "_rows", []):
            group.remove(row)
        group._rows = []

    def refresh_configured(self):
        self._clear(self.configured)
        cfg = config.load()
        default = cfg.get("general", "provider", fallback="")
        pids = config.providers(cfg)
        if not pids:
            self._add(self.configured, Adw.ActionRow(
                title="None yet", subtitle="Add one below. Dictionary look-ups work without one."))
        for pid in pids:
            p = Provider.from_config(cfg, pid)
            row = Adw.ActionRow(title=p.name, subtitle=p.model + ("  ·  default" if pid == default else ""),
                                activatable=True)
            row.connect("activated", lambda _r, pid=pid, p=p: self.open_provider(p.preset or pid, pid))
            if pid != default:
                star = Gtk.Button(icon_name="non-starred-symbolic", tooltip_text="Make default",
                                  valign=Gtk.Align.CENTER, css_classes=["flat"])
                star.connect("clicked", lambda _b, pid=pid: self.make_default(pid))
                row.add_suffix(star)
            remove = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove",
                                valign=Gtk.Align.CENTER, css_classes=["flat"])
            remove.connect("clicked", lambda _b, pid=pid, name=p.name: self.confirm_remove(pid, name))
            row.add_suffix(remove)
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            self._add(self.configured, row)

    def refresh_available(self):
        self._clear(self.available)
        found = {f.pid: f for f in self.found}
        cfg = config.load()
        have = {cfg.get(pid, "preset", fallback=pid) for pid in config.providers(cfg)}
        options = [(pid, found[pid].detail, True) for pid in PRESETS if pid in found and pid not in have] + \
                  [(pid, self.hint(pid), False) for pid in PRESETS if pid not in found and pid not in have]
        options.append(("custom", "Any OpenAI-compatible base URL: vLLM, LocalAI, a homelab box…", False))
        for pid, detail, ok in options:
            name = PRESETS[pid][0] if pid in PRESETS else "Other server…"
            row = Adw.ActionRow(title=name, subtitle=detail, activatable=True)
            if ok:
                row.add_prefix(Gtk.Image(icon_name="object-select-symbolic", css_classes=["success"],
                                         tooltip_text="Detected on this computer"))
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda _r, pid=pid: self.open_provider(pid))
            self._add(self.available, row)

    def _add(self, group, row):
        group.add(row)
        group._rows.append(row)

    def hint(self, pid):
        p = PRESETS[pid]
        if p[4]:
            return f"Not running at {p[2].removesuffix('/v1')}"
        if pid == "claude-code":
            return "Not installed"
        return "Needs an API key"

    def on_detected(self, found, _error):
        # Only the "Add" list changes; rebuilding the other group would move keyboard focus.
        self.found = found or []
        self.refresh_available()

    def make_default(self, pid):
        cfg = config.load()
        cfg.set("general", "provider", pid)
        config.save(cfg)
        self.refresh()
        self.on_changed()

    def confirm_remove(self, pid, name):
        dialog = Adw.AlertDialog(heading=f"Remove {name}?",
                                 body="Its saved API key is deleted too. You can add it again later.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", lambda _d, r: r == "remove" and self.remove(pid))
        dialog.present(self)

    def remove(self, pid):
        cfg = config.load()
        config.forget_key(pid)
        cfg.remove_section(pid)
        if cfg.get("general", "provider", fallback="") == pid:
            rest = config.providers(cfg)
            cfg.set("general", "provider", rest[0] if rest else "")
        config.save(cfg)
        self.refresh()
        self.on_changed()

    # ---- add / edit a provider -------------------------------------------------------

    def open_provider(self, preset_id, pid=None):
        cfg = config.load()
        editing = pid and cfg.has_section(pid)
        preset = PRESETS.get(preset_id)
        name = cfg.get(pid, "name", fallback=None) if editing else None
        title = name or (preset[0] if preset else "Other server")
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup()
        page.add(group)
        state = {"models": [], "key_env": next((f.key_env for f in self.found if f.pid == preset_id), "")}

        name_row = url_row = key_row = None
        if preset_id == "custom":
            name_row = Adw.EntryRow(title="Name", text=name or "")
            url_row = Adw.EntryRow(title="Base URL (ending in /v1)",
                                   text=cfg.get(pid, "base_url", fallback="") if editing else "http://")
            group.add(name_row)
            group.add(url_row)
        elif preset and preset[4]:
            url_row = Adw.EntryRow(title="Address",
                                   text=cfg.get(pid, "base_url", fallback=preset[2]) if editing else preset[2])
            group.add(url_row)

        needs_key = preset_id == "custom" or (preset and preset[3])
        if needs_key:
            if state["key_env"]:
                group.add(Adw.ActionRow(title="API key", subtitle=f"Using ${state['key_env']} from your environment"))
            else:
                saved = editing and config.get_key(cfg, pid)
                key_row = Adw.PasswordEntryRow(
                    title=("API key (saved; type to replace)" if saved else
                           "API key" + (" (optional)" if preset_id == "custom" else "")))
                group.add(key_row)
                if preset and preset[6]:
                    link = Adw.ActionRow(title="Get an API key", subtitle=preset[6], activatable=True)
                    link.add_suffix(Gtk.Image(icon_name="adw-external-link-symbolic"))
                    link.connect("activated", lambda *_: Gtk.UriLauncher.new(preset[6]).launch(None, None, None))
                    group.add(link)

        models_group = Adw.PreferencesGroup(title="Model")
        page.add(models_group)
        model_list = Gtk.StringList()
        model_row = Adw.ComboRow(title="Model", model=model_list, enable_search=True,
                                 expression=Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
        refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Load the model list",
                                 valign=Gtk.Align.CENTER, css_classes=["flat"])
        model_row.add_suffix(refresh_btn)
        custom_model = Adw.EntryRow(title="…or type a model name")
        models_group.add(model_row)
        models_group.add(custom_model)

        status = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, css_classes=["dim-label"], margin_top=8)
        save_btn = Gtk.Button(label="Test and save", css_classes=["suggested-action", "pill"],
                              halign=Gtk.Align.CENTER, margin_top=18)
        actions = Adw.PreferencesGroup()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(save_btn)
        box.append(status)
        actions.add(box)
        page.add(actions)

        def build():
            """A Provider from what's typed in the form (key not stored yet)."""
            base = url_row.get_text().strip() if url_row else None
            if preset_id == "custom":
                p = Provider(pid="custom", name=name_row.get_text().strip() or "Custom", type="openai",
                             base_url=base, preset="custom")
            else:
                p = Provider.from_preset(preset_id, base_url=base)
            typed = key_row.get_text().strip() if key_row else ""
            p.api_key = typed or (GLib.getenv(state["key_env"]) if state["key_env"] else "") or \
                (config.get_key(cfg, pid) if editing else "")
            return p

        def load_models(*_):
            status.set_text("Loading models…")
            in_thread(lambda: build().list_models(), show_models)

        def show_models(models, error):
            if error:
                status.set_text(error)
                return
            state["models"] = models
            model_list.splice(0, model_list.get_n_items(), models)
            current = cfg.get(pid, "model", fallback="") if editing else ""
            choice = current if current in models else build().default_model(models)
            if choice in models:
                model_row.set_selected(models.index(choice))
            status.set_text(f"Found {len(models)} model{'s' * (len(models) != 1)}." +
                            ("" if preset and preset[4] else " A fast, inexpensive one is preselected."))

        def save(*_):
            p = build()
            typed_model = custom_model.get_text().strip()
            item = model_row.get_selected_item()
            p.model = typed_model or (item.get_string() if item else "")
            if not p.model:
                status.set_text("Choose or type a model first.")
                return
            if preset_id == "custom" and not p.base_url.startswith("http"):
                status.set_text("Enter the server's base URL, e.g. http://localhost:8000/v1")
                return
            save_btn.set_sensitive(False)
            status.set_text(f"Sending a test message to {p.model}…")
            in_thread(p.test, lambda reply, error: saved(p, reply, error))

        def saved(p, reply, error):
            save_btn.set_sensitive(True)
            if error:
                status.set_text(f"That didn't work: {error}")
                return
            c = config.load()
            section = pid or (preset_id if preset_id != "custom" else
                              "custom-" + ("".join(ch for ch in p.name.lower() if ch.isalnum()) or "server"))
            if not c.has_section(section):
                c.add_section(section)
            c.set(section, "preset", preset_id)
            if preset_id == "custom":
                c.set(section, "type", "openai")
                c.set(section, "name", p.name)
            if url_row:
                c.set(section, "base_url", p.base_url)
            c.set(section, "model", p.model)
            c.set(section, "models", ",".join(state["models"] or [p.model]))
            if state["key_env"]:
                c.set(section, "key", f"env:{state['key_env']}")
            elif key_row and key_row.get_text().strip():
                config.store_key(c, section, key_row.get_text().strip())
            elif not c.has_option(section, "key"):
                c.set(section, "key", "none")
            if not c.get("general", "provider", fallback=""):
                c.set("general", "provider", section)
            config.save(c)
            self.add_toast(Adw.Toast(title=f"{p.name} · {p.model} works and is saved"))
            self.pop_subpage()
            self.refresh()
            self.on_changed()

        refresh_btn.connect("clicked", load_models)
        save_btn.connect("clicked", save)
        if key_row:
            key_row.connect("entry-activated", load_models)

        view = Adw.ToolbarView(content=page)
        view.add_top_bar(Adw.HeaderBar())
        self.push_subpage(Adw.NavigationPage(title=title, child=view))
        # Load models straight away unless we still need a key from the user.
        if not needs_key or state["key_env"] or editing or preset_id == "custom":
            load_models()
        else:
            status.set_text("Paste your API key, then press Enter to load the models.")

    # ---- General page ---------------------------------------------------------------

    def general_page(self):
        page = Adw.PreferencesPage(title="General", icon_name="preferences-system-symbolic")

        keys = shortcut_settings()
        group = Adw.PreferencesGroup(title="Keyboard shortcut")
        if keys:
            row = Adw.ActionRow(title="Look up the selected text", activatable=True,
                                subtitle="Click to change")
            label = Gtk.ShortcutLabel(accelerator=keys.get_string("binding"), valign=Gtk.Align.CENTER)
            row.add_suffix(label)
            row.connect("activated", lambda *_: self.capture_shortcut(keys, label))
        else:
            row = Adw.ActionRow(title="Set it in your desktop's keyboard settings",
                                subtitle="Bind a shortcut to the command: lookup-chat")
        group.add(row)
        page.add(group)

        group = Adw.PreferencesGroup(title="History")
        cfg = config.load()
        switch = Adw.SwitchRow(title="Remember recent look-ups",
                               subtitle="Stored only on this computer",
                               active=cfg.get("general", "history", fallback="on") != "off")
        switch.connect("notify::active", lambda s, _p: self.set_general("history", "on" if s.get_active() else "off"))
        group.add(switch)
        clear = Adw.ActionRow(title="Clear history")
        clear_btn = Gtk.Button(label="Clear", valign=Gtk.Align.CENTER, css_classes=["destructive-action"])
        clear_btn.connect("clicked", lambda *_: (history.clear(), self.add_toast(Adw.Toast(title="History cleared"))))
        clear.add_suffix(clear_btn)
        group.add(clear)
        page.add(group)

        page.add(self.context_group(cfg))

        terms = terminal.installed()
        if terms:
            group = Adw.PreferencesGroup(title="Terminal",
                                         description="Used for “Continue in Claude Code”.")
            current = cfg.get("general", "terminal", fallback="")
            combo = Adw.ComboRow(title="Terminal app", model=Gtk.StringList.new(["Automatic", *terms]))
            combo.set_selected(terms.index(current) + 1 if current in terms else 0)
            combo.connect("notify::selected", lambda c, _p: self.set_general(
                "terminal", "" if c.get_selected() == 0 else terms[c.get_selected() - 1]))
            group.add(combo)
            page.add(group)

        group = Adw.PreferencesGroup(title="About")
        about = Adw.ActionRow(title=f"lookup-chat {VERSION}", subtitle="github.com/jskrt/lookup-chat",
                              activatable=True)
        about.add_suffix(Gtk.Image(icon_name="adw-external-link-symbolic"))
        about.connect("activated", lambda *_: Gtk.UriLauncher.new(
            "https://github.com/jskrt/lookup-chat").launch(None, None, None))
        group.add(about)
        page.add(group)
        return page

    def context_group(self, cfg):
        """Personal context for local models: on/off, the profile file, the archive index."""
        group = Adw.PreferencesGroup(
            title="Personal context",
            description="Local models (Ollama, LM Studio, your own servers) can know about you: a profile "
                        "you write, plus relevant bits of your past Claude Code conversations. "
                        "Cloud providers never get it.")
        switch = Adw.SwitchRow(title="Use my profile and past Claude Code chats",
                               active=cfg.get("general", "context", fallback="on") != "off")
        switch.connect("notify::active", lambda s, _p: self.set_general("context", "on" if s.get_active() else "off"))
        group.add(switch)

        prof = Adw.ActionRow(title="Profile", subtitle=archive.PROFILE.replace(GLib.get_home_dir(), "~"))
        edit = Gtk.Button(label="Edit", valign=Gtk.Align.CENTER)

        def open_profile(*_):
            if not os.path.exists(archive.PROFILE):
                os.makedirs(os.path.dirname(archive.PROFILE), exist_ok=True)
                with open(archive.PROFILE, "w") as f:
                    f.write("# About me\n\n<!-- Who you are, your setup, projects and how you like answers. "
                            "Only local models see this. -->\n")
            Gtk.FileLauncher.new(Gio.File.new_for_path(archive.PROFILE)).launch(None, None, None)

        edit.connect("clicked", open_profile)
        prof.add_suffix(edit)
        group.add(prof)

        arch = Adw.ActionRow(title="Archive of Claude Code chats", subtitle=archive.describe())
        update = Gtk.Button(label="Update", valign=Gtk.Align.CENTER)

        def run_update(*_):
            update.set_sensitive(False)

            def work():
                if not archive.has_model():
                    GLib.idle_add(arch.set_subtitle, f"Downloading the search model ({archive.EMBED_MODEL}, ~600 MB)…")
                    archive.pull_model()
                return archive.update(lambda n, t: GLib.idle_add(arch.set_subtitle, f"Indexing {n}/{t}…"))

            def done(_result, error):
                update.set_sensitive(True)
                arch.set_subtitle(f"Couldn't update: {error}" if error else archive.describe())

            in_thread(work, done)

        update.connect("clicked", run_update)
        arch.add_suffix(update)
        group.add(arch)
        return group

    def set_general(self, key, value):
        cfg = config.load()
        cfg.set("general", key, value)
        config.save(cfg)

    def capture_shortcut(self, keys, label):
        dialog = Adw.AlertDialog(heading="Press the new shortcut",
                                 body="Use a modifier like Super, Ctrl or Alt. Esc cancels, Backspace disables it.")
        dialog.add_response("cancel", "Cancel")
        ctrl = Gtk.EventControllerKey()

        def on_key(_c, keyval, _code, state):
            mods = state & Gtk.accelerator_get_default_mod_mask()
            if keyval in (Gdk.KEY_Escape,) and not mods:
                dialog.close()
                return True
            if keyval == Gdk.KEY_BackSpace and not mods:
                accel = ""
            elif not mods or keyval in (Gdk.KEY_Super_L, Gdk.KEY_Super_R, Gdk.KEY_Control_L, Gdk.KEY_Control_R,
                                        Gdk.KEY_Alt_L, Gdk.KEY_Alt_R, Gdk.KEY_Shift_L, Gdk.KEY_Shift_R):
                return True  # wait for a full combination
            else:
                accel = Gtk.accelerator_name(Gdk.keyval_to_lower(keyval), mods)
            keys.set_string("binding", accel)
            label.set_accelerator(accel)
            dialog.close()
            return True

        ctrl.connect("key-pressed", on_key)
        dialog.add_controller(ctrl)
        dialog.present(self)


def run(app_id):
    """`lookup-chat --settings`: the Settings window on its own."""
    Gtk.Window.set_default_icon_name(app_id)
    app = Adw.Application(application_id=app_id, flags=Gio.ApplicationFlags.NON_UNIQUE)

    def on_activate(a):
        # With no parent, the dialog opens as its own window.
        dialog = SettingsDialog()
        dialog.connect("closed", lambda *_: a.release())
        a.hold()
        dialog.present(None)

    app.connect("activate", on_activate)
    return app.run([])

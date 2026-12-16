# SPDX-License-Identifier: MIT
"""Settings file (~/.config/lookup-chat/config.ini) and API key storage.

Each configured provider is a section; [general] names the default one:

    [general]
    provider = ollama

    [ollama]
    preset = ollama
    type = openai
    base_url = http://localhost:11434/v1
    model = llama3.2
    models = llama3.2,qwen2.5:7b        ; cached list for the model menu
    key = none                          ; none | env:VAR | keyring | file
    api_key =                           ; only when key = file

API keys go to the desktop keyring (GNOME Keyring / KWallet via libsecret) when
available, otherwise into this file with 0600 permissions.
"""
import configparser
import os

from gi.repository import GLib

from . import APP_ID

CONFIG_DIR = os.path.join(GLib.get_user_config_dir(), "lookup-chat")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.ini")

try:
    import gi
    gi.require_version("Secret", "1")
    from gi.repository import Secret
    SECRET_SCHEMA = Secret.Schema.new(APP_ID, Secret.SchemaFlags.NONE,
                                      {"provider": Secret.SchemaAttributeType.STRING})
except (ImportError, ValueError):
    Secret = None


def load():
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(CONFIG_PATH)
    if not cfg.has_section("general"):
        cfg.add_section("general")
    return cfg


def save(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    fd = os.open(CONFIG_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("# lookup-chat settings. Re-run `lookup-chat --setup` to change them.\n")
        cfg.write(f)


def providers(cfg):
    """Configured provider ids, default first."""
    ids = [s for s in cfg.sections() if s != "general"]
    default = cfg.get("general", "provider", fallback=None)
    return sorted(ids, key=lambda i: i != default)


# ---- API keys --------------------------------------------------------------------

def store_key(cfg, pid, key):
    """Save an API key for provider `pid`; returns where it went."""
    if Secret:
        try:
            Secret.password_store_sync(SECRET_SCHEMA, {"provider": pid}, Secret.COLLECTION_DEFAULT,
                                       f"lookup-chat API key ({pid})", key, None)
            cfg.set(pid, "key", "keyring")
            cfg.remove_option(pid, "api_key")
            return "your desktop keyring"
        except GLib.Error:
            pass  # no keyring daemon (e.g. a minimal session); fall back to the file
    cfg.set(pid, "key", "file")
    cfg.set(pid, "api_key", key)
    return f"{CONFIG_PATH} (readable only by you)"


def get_key(cfg, pid):
    where = cfg.get(pid, "key", fallback="none")
    if where.startswith("env:"):
        return os.environ.get(where[4:], "")
    if where == "keyring" and Secret:
        try:
            return Secret.password_lookup_sync(SECRET_SCHEMA, {"provider": pid}, None) or ""
        except GLib.Error:
            return ""
    if where == "file":
        return cfg.get(pid, "api_key", fallback="")
    return ""


def forget_key(pid):
    """Remove one provider's key from the keyring."""
    if Secret:
        try:
            Secret.password_clear_sync(SECRET_SCHEMA, {"provider": pid}, None)
        except GLib.Error:
            pass


def forget_keys():
    """Remove every lookup-chat key from the keyring."""
    if Secret:
        try:
            Secret.password_clear_sync(SECRET_SCHEMA, {}, None)
        except GLib.Error:
            pass

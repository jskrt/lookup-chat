# SPDX-License-Identifier: MIT
"""`lookup-chat --setup`: pick an AI provider and model.

Interactive by default. For scripts:
  lookup-chat --setup --provider ollama --model llama3.2
  lookup-chat --setup --provider openai --api-key-env OPENAI_API_KEY
  lookup-chat --setup --provider custom --name "Homelab" --base-url http://box:8000/v1 --model qwen3
"""
import argparse
import getpass
import os
import sys

from . import config
from .providers import PRESETS, Provider, ProviderError, detect

BOLD, DIM, GREEN, RED, RESET = ("\033[1m", "\033[2m", "\033[32m", "\033[31m", "\033[0m") \
    if sys.stdout.isatty() else ("",) * 5


def ask(prompt, default=""):
    try:
        answer = input(f"{prompt}{f' [{default}]' if default else ''}: ").strip()
    except EOFError:
        sys.exit(1)
    return answer or default


def choose(title, options, default=1):
    """Numbered menu; returns the chosen index (0-based)."""
    print(f"\n{BOLD}{title}{RESET}")
    for i, (label, detail) in enumerate(options, 1):
        print(f"  {i:>2}. {label}" + (f"  {DIM}{detail}{RESET}" if detail else ""))
    while True:
        a = ask("Choose a number", str(default))
        if a.isdigit() and 1 <= int(a) <= len(options):
            return int(a) - 1
        print("  Please enter one of the numbers above.")


def pick_model(provider, models):
    default = provider.default_model(models)
    if not models:
        return ask("Model name (see your provider's docs)", default)
    shown = models
    while True:
        if len(shown) > 25:
            print(f"\n{len(shown)} models. Type part of a name to narrow the list, or press Enter for "
                  f"{BOLD}{default}{RESET}.")
            q = ask("Filter")
            if not q:
                return default
            narrowed = [m for m in models if q.lower() in m.lower()]
            if not narrowed:
                print("  No match.")
                continue
            shown = narrowed
            continue
        options = [(m, "suggested: fast and cheap" if m == default else "") for m in shown]
        options.append(("Type a model name…", ""))
        i = choose("Which model?", options, shown.index(default) + 1 if default in shown else 1)
        return ask("Model name") if i == len(shown) else shown[i]


def configure(cfg, pid, preset_id, base_url=None, name=None, api_key=None, key_env=None, model=None,
              interactive=True):
    """Fill in a provider section, list its models, pick one, and test it."""
    p = PRESETS.get(preset_id)
    if not cfg.has_section(pid):
        cfg.add_section(pid)
    cfg.set(pid, "preset", preset_id)
    if preset_id == "custom":
        cfg.set(pid, "type", "openai")
        cfg.set(pid, "name", name or "Custom")
        cfg.set(pid, "base_url", base_url)
    elif base_url:
        cfg.set(pid, "base_url", base_url)

    needs_key = p and (p[3] or preset_id == "anthropic")
    if key_env:
        cfg.set(pid, "key", f"env:{key_env}")
    elif api_key:
        print(f"  Saved the key to {config.store_key(cfg, pid, api_key)}.")
    elif needs_key and interactive and config.get_key(cfg, pid) == "":
        if p[6]:
            print(f"\n  Get a key at {p[6]}")
        key = getpass.getpass(f"  Paste your {p[0]} API key (input hidden): ").strip()
        if key:
            print(f"  Saved the key to {config.store_key(cfg, pid, key)}.")
    elif preset_id == "custom" and interactive and not api_key:
        key = getpass.getpass("  API key, if the server needs one (Enter to skip): ").strip()
        if key:
            print(f"  Saved the key to {config.store_key(cfg, pid, key)}.")
    if not cfg.has_option(pid, "key"):
        cfg.set(pid, "key", "none")

    provider = Provider.from_config(cfg, pid)
    print(f"\n  Getting the model list from {provider.name}…")
    try:
        models = provider.list_models()
    except ProviderError as e:
        print(f"  {RED}{e}{RESET}")
        models = []
    if model:
        chosen = model
    elif interactive:
        chosen = pick_model(provider, models)
    else:
        chosen = provider.default_model(models)
    if not chosen:
        raise ProviderError("No model chosen.")
    cfg.set(pid, "model", chosen)
    cfg.set(pid, "models", ",".join(models))
    provider.model = chosen

    print(f"  Testing {provider.name} · {chosen}…", end=" ", flush=True)
    try:
        reply = provider.test()
        print(f"{GREEN}✓{RESET} {DIM}(answered: {reply[:40]!r}){RESET}")
        return True
    except ProviderError as e:
        print(f"{RED}✗{RESET}\n  {e}")
        return False


def interactive_setup(cfg):
    print(f"{BOLD}lookup-chat setup{RESET}: choose which AI answers your look-ups.")
    print("Looking for AI tools on this computer…")
    found = detect()
    seen = {f.pid for f in found}

    options, actions = [], []
    for f in found:
        options.append((f"{PRESETS[f.pid][0]}  {GREEN}✓ available{RESET}", f.detail))
        actions.append((f.pid, f.key_env))
    for pid, p in PRESETS.items():
        if pid in seen:
            continue
        if p[4]:
            detail = f"local, not running (default {p[2].rsplit('/v1', 1)[0]})"
        elif pid == "claude-code":
            detail = "not installed"
        else:
            detail = "needs an API key"
        options.append((p[0], detail))
        actions.append((pid, ""))
    options.append(("Other OpenAI-compatible server…", "any base URL, e.g. vLLM, LocalAI, a homelab box"))
    actions.append(("custom", ""))

    while True:
        i = choose("Which provider?", options)
        preset_id, key_env = actions[i]
        pid, base_url, name = preset_id, None, None
        if preset_id == "custom":
            name = ask("Name to show for it", "Custom")
            base_url = ask("Base URL (ending in /v1)", "http://localhost:8000/v1")
            pid = "custom-" + ("".join(c for c in name.lower() if c.isalnum()) or "server")
        elif PRESETS[preset_id][4] and preset_id not in seen:
            base_url = ask(f"{PRESETS[preset_id][0]} address", PRESETS[preset_id][2])
        elif preset_id == "claude-code" and preset_id not in seen:
            print(f"  Install Claude Code from {PRESETS['claude-code'][6]}, run `claude` once to log in, "
                  "then run `lookup-chat --setup` again.")
            continue
        ok = configure(cfg, pid, preset_id, base_url=base_url, name=name, key_env=key_env or None)
        if ok or ask("It didn't work. Save it anyway? (y/N)", "n").lower().startswith("y"):
            cfg.set("general", "provider", pid)
            config.save(cfg)
            print(f"\n{GREEN}Saved.{RESET} {Provider.from_config(cfg, pid).name} is your default. "
                  f"Settings: {config.CONFIG_PATH}")
            if not ask("Add another provider to the popup's model menu? (y/N)", "n").lower().startswith("y"):
                return 0
        elif not ask("Try a different provider? (Y/n)", "y").lower().startswith("y"):
            return 1


def main(argv):
    ap = argparse.ArgumentParser(prog="lookup-chat --setup", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", help="preset id (" + ", ".join(PRESETS) + ") or 'custom'")
    ap.add_argument("--model")
    ap.add_argument("--base-url")
    ap.add_argument("--name", help="display name for a custom provider")
    ap.add_argument("--api-key-env", help="environment variable that holds the API key")
    ap.add_argument("--list", action="store_true", help="show detected providers and exit")
    ap.add_argument("--force", action="store_true", help="save even if the test message fails")
    args = ap.parse_args(argv)

    cfg = config.load()
    if args.list:
        for f in detect():
            print(f"{f.pid:12} {PRESETS[f.pid][0]:16} {f.detail}")
        return 0
    if not args.provider:
        if not sys.stdin.isatty():
            sys.exit("lookup-chat --setup needs a terminal, or pass --provider (see --help).")
        return interactive_setup(cfg)

    preset = args.provider if args.provider in PRESETS or args.provider == "custom" else None
    if not preset:
        sys.exit(f"Unknown provider {args.provider!r}. Choose from: {', '.join(PRESETS)}, custom")
    if preset == "custom" and not args.base_url:
        sys.exit("--provider custom needs --base-url")
    pid = preset if preset != "custom" else "custom-" + "".join(
        c for c in (args.name or "custom").lower() if c.isalnum())
    key = os.environ.get("LOOKUP_CHAT_API_KEY")  # lets scripts pass a key without it showing in `ps`
    ok = configure(cfg, pid, preset, base_url=args.base_url, name=args.name, api_key=key,
                   key_env=args.api_key_env, model=args.model, interactive=False)
    if not ok and not args.force:
        print("Not saved (use --force to save anyway).")
        return 1
    cfg.set("general", "provider", pid)
    config.save(cfg)
    print(f"Saved: {Provider.from_config(cfg, pid).name} · {cfg.get(pid, 'model')} is the default.")
    return 0 if ok else 1

# SPDX-License-Identifier: MIT
"""Tests for everything except the GTK windows: providers, Markdown, settings, history, sources.

Run with:  python3 -m unittest discover -s tests -v
"""
import contextlib
import io
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from lookup_chat import archive, config, history, markdown, providers, sources  # noqa: E402
from lookup_chat.providers import Cancelled, Provider, ProviderError  # noqa: E402

import mock_server  # noqa: E402

SERVER = mock_server.start()


def openai_provider(key="good-key", model="gpt-test-mini"):
    p = Provider(pid="test", name="Test", type="openai", base_url=SERVER.url + "/v1", api_key=key)
    p.model = model
    return p


def anthropic_provider(key="good-key"):
    p = Provider(pid="anthropic", name="Anthropic API", type="anthropic",
                 base_url=SERVER.url + "/anthropic/v1", api_key=key, preset="anthropic")
    p.model = "claude-test-haiku"
    return p


class TempConfig(unittest.TestCase):
    """Point the settings file and history at a temporary folder, with no keyring."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patches = [
            mock.patch.object(config, "CONFIG_DIR", self.tmp.name),
            mock.patch.object(config, "CONFIG_PATH", os.path.join(self.tmp.name, "config.ini")),
            mock.patch.object(config, "Secret", None),
            mock.patch.object(history, "PATH", os.path.join(self.tmp.name, "history.json")),
            # Never read the real profile, transcripts or archive index.
            mock.patch.object(archive, "PROFILE", os.path.join(self.tmp.name, "no-profile.md")),
            mock.patch.object(archive, "TRANSCRIPTS", os.path.join(self.tmp.name, "no-transcripts")),
            mock.patch.object(archive, "STATE", os.path.join(self.tmp.name, "no-archive")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)


class TestOpenAI(unittest.TestCase):
    def test_streams_and_returns_the_answer(self):
        updates = []
        text, state = openai_provider().chat([{"role": "user", "content": "hello"}], on_text=updates.append)
        self.assertEqual(text, "[gpt-test-mini] 2 messages, 0 images: hello")
        self.assertGreater(len(updates), 3)  # arrived in pieces
        self.assertEqual(updates[-1], text)
        self.assertIsNone(state)

    def test_sends_system_prompt_history_and_auth(self):
        SERVER.requests.clear()
        history_ = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
                    {"role": "user", "content": "c"}]
        openai_provider().chat(history_)
        req = SERVER.requests[-1]
        self.assertEqual(req["headers"]["authorization"], "Bearer good-key")
        msgs = req["body"]["messages"]
        self.assertEqual(msgs[0]["role"], "system")
        self.assertEqual([m["content"] for m in msgs[1:]], ["a", "b", "c"])
        self.assertTrue(req["body"]["stream"])

    def test_images_become_content_parts(self):
        text, _ = openai_provider().chat([{"role": "user", "content": "what's this", "images": [b"PNG1"]}])
        self.assertIn("1 images: what's this", text)
        part = SERVER.requests[-1]["body"]["messages"][-1]["content"][1]
        self.assertTrue(part["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_thinking_is_hidden_even_split_across_chunks(self):
        updates = []
        text, _ = openai_provider().chat([{"role": "user", "content": "think"}], on_text=updates.append)
        self.assertEqual(text, "Answer here")
        self.assertFalse(any("hmm" in u or "<thi" in u for u in updates))

    def test_bad_key_gives_a_helpful_error(self):
        with self.assertRaises(ProviderError) as e:
            openai_provider(key="bad-key").chat([{"role": "user", "content": "x"}])
        self.assertIn("HTTP 401 (check the API key)", str(e.exception))
        self.assertIn("Incorrect API key", str(e.exception))

    def test_unreachable_server(self):
        p = Provider(pid="x", name="X", type="openai", base_url="http://127.0.0.1:9/v1", model="m")
        with self.assertRaises(ProviderError) as e:
            p.chat([{"role": "user", "content": "x"}])
        self.assertIn("Couldn't reach", str(e.exception))

    def test_cancel_stops_and_keeps_the_partial_answer(self):
        cancel = threading.Event()
        threading.Timer(0.3, cancel.set).start()
        with self.assertRaises(Cancelled) as e:
            openai_provider().chat([{"role": "user", "content": "slow"}], cancel=cancel)
        self.assertTrue(e.exception.partial.startswith("word0 word1"))
        self.assertNotIn("word199", e.exception.partial)

    def test_list_models_hides_non_chat_models(self):
        self.assertEqual(openai_provider().list_models(), ["gpt-test-large", "gpt-test-mini"])

    def test_ollama_requests_skip_thinking_and_keep_the_model_loaded(self):
        p = openai_provider()
        p.preset = "ollama"
        p.chat([{"role": "user", "content": "x"}])
        body = SERVER.requests[-1]["body"]
        self.assertEqual(body["reasoning_effort"], "none")
        self.assertEqual(body["keep_alive"], "15m")


class TestAnthropic(unittest.TestCase):
    def test_streams_with_the_right_request_shape(self):
        SERVER.requests.clear()
        text, _ = anthropic_provider().chat([{"role": "user", "content": "hi", "images": [b"PNG"]}])
        self.assertEqual(text, "[claude-test-haiku] 1 messages, 1 images: hi")
        req = SERVER.requests[-1]
        self.assertEqual(req["headers"]["x-api-key"], "good-key")
        self.assertEqual(req["headers"]["anthropic-version"], "2023-06-01")
        self.assertIn("Look Up", req["body"]["system"])
        self.assertEqual(req["body"]["messages"][0]["content"][0]["source"]["media_type"], "image/png")

    def test_models_and_bad_key(self):
        self.assertEqual(anthropic_provider().list_models(), ["claude-test-haiku", "claude-test-sonnet"])
        self.assertEqual(anthropic_provider().default_model(["claude-test-sonnet", "claude-test-haiku"]),
                         "claude-test-haiku")
        with self.assertRaises(ProviderError) as e:
            anthropic_provider(key="bad-key").list_models()
        self.assertIn("invalid x-api-key", str(e.exception))


class TestProviderHelpers(unittest.TestCase):
    def test_default_model_prefers_fast_cheap_ones(self):
        p = Provider.from_preset("openai")
        self.assertEqual(p.default_model(["gpt-5", "gpt-5-mini", "o3"]), "gpt-5-mini")
        self.assertEqual(Provider.from_preset("gemini").default_model(
            ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.5-flash-lite"]), "gemini-2.5-flash-lite")
        self.assertEqual(Provider.from_preset("ollama").default_model(["llama3.2", "qwen3:8b"]), "qwen3:8b")

    def test_transcript(self):
        t = providers.transcript([{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
                                  {"role": "user", "content": "c"}])
        self.assertIn("User: a", t)
        self.assertIn("Assistant: b", t)
        self.assertTrue(t.endswith("The user now says: c"))
        self.assertEqual(providers.transcript([{"role": "user", "content": "only"}]), "only")

    def test_detect_finds_api_keys_in_the_environment(self):
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "x"}, clear=False), \
             mock.patch.object(providers, "claude_path", return_value=None), \
             mock.patch.object(Provider, "list_models", side_effect=ProviderError("down")):
            found = {f.pid: f for f in providers.detect()}
        self.assertIn("groq", found)
        self.assertEqual(found["groq"].key_env, "GROQ_API_KEY")
        self.assertNotIn("ollama", found)
        self.assertNotIn("claude-code", found)

    def test_detect_finds_running_local_servers(self):
        def fake_models(self, timeout=8):
            if self.preset == "ollama":
                return ["llama3.2"]
            raise ProviderError("not running")
        with mock.patch.object(providers, "claude_path", return_value="/usr/bin/claude"), \
             mock.patch.object(Provider, "list_models", fake_models):
            found = {f.pid: f for f in providers.detect()}
        self.assertEqual(found["ollama"].models, ["llama3.2"])
        self.assertIn("claude-code", found)
        self.assertNotIn("lmstudio", found)


class TestMarkdown(unittest.TestCase):
    def test_inline_formatting_is_escaped_and_converted(self):
        [(kind, text)] = markdown.render("**bold** *it* `a<b` [docs](https://x.org)")
        self.assertEqual(kind, "text")
        self.assertEqual(text, '<b>bold</b> <i>it</i> <tt>a&lt;b</tt> <a href="https://x.org">docs</a>')

    def test_lists_and_headings(self):
        [(_, text)] = markdown.render("# Title\n- a\n  - b\n1. one")
        self.assertEqual(text.split("\n"), ["<b>Title</b>", "•  a", "  •  b", "1.  one"])

    def test_code_blocks_including_unfinished_ones(self):
        blocks = markdown.render("Run:\n```sh\necho <hi>\n```\nthen\n```py\nprint(1")
        self.assertEqual(blocks, [("text", "Run:"), ("code", "echo <hi>", "sh"), ("text", "then"),
                                  ("code", "print(1", "py")])

    def test_to_plain(self):
        self.assertEqual(markdown.to_plain("**A** & `b`\n```\nx < y\n```"), "A & b\n\nx < y")

    def test_unbalanced_markers_stay_valid_markup(self):
        from gi.repository import Pango
        for text in ["**unclosed", "a * b * c", "<b>not html</b>", "2 * 3 = 6"]:
            for kind, *rest in markdown.render(text):
                if kind == "text":
                    Pango.parse_markup(rest[0], -1, "\0")  # raises if invalid


class TestConfigAndKeys(TempConfig):
    def test_keys_fall_back_to_a_private_file(self):
        cfg = config.load()
        cfg.add_section("openai")
        where = config.store_key(cfg, "openai", "sk-secret")
        config.save(cfg)
        self.assertIn("readable only by you", where)
        self.assertEqual(oct(os.stat(config.CONFIG_PATH).st_mode & 0o777), "0o600")
        self.assertEqual(config.get_key(config.load(), "openai"), "sk-secret")

    def test_env_keys_are_read_not_copied(self):
        cfg = config.load()
        cfg.add_section("groq")
        cfg.set("groq", "key", "env:LC_TEST_KEY")
        with mock.patch.dict(os.environ, {"LC_TEST_KEY": "from-env"}):
            self.assertEqual(config.get_key(cfg, "groq"), "from-env")
        config.save(cfg)
        with open(config.CONFIG_PATH) as f:
            self.assertNotIn("from-env", f.read())

    def test_default_provider_is_listed_first(self):
        cfg = config.load()
        for pid in ("a", "b", "c"):
            cfg.add_section(pid)
        cfg.set("general", "provider", "b")
        self.assertEqual(config.providers(cfg), ["b", "a", "c"])


class TestSetupWizard(TempConfig):
    def test_non_interactive_setup_saves_a_working_provider(self):
        from lookup_chat import setup_wizard
        with mock.patch.dict(os.environ, {"LOOKUP_CHAT_API_KEY": "good-key"}), \
             contextlib.redirect_stdout(io.StringIO()):
            code = setup_wizard.main(["--provider", "custom", "--name", "Mock", "--base-url",
                                      SERVER.url + "/v1"])
        self.assertEqual(code, 0)
        cfg = config.load()
        self.assertEqual(cfg.get("general", "provider"), "custom-mock")
        self.assertEqual(cfg.get("custom-mock", "model"), "gpt-test-mini")  # the "mini" one is suggested
        self.assertEqual(config.get_key(cfg, "custom-mock"), "good-key")

    def test_failed_setup_is_not_saved(self):
        from lookup_chat import setup_wizard
        with mock.patch.dict(os.environ, {"LOOKUP_CHAT_API_KEY": "bad-key"}), \
             contextlib.redirect_stdout(io.StringIO()):
            code = setup_wizard.main(["--provider", "custom", "--name", "Mock", "--base-url",
                                      SERVER.url + "/v1", "--model", "gpt-test-mini"])
        self.assertEqual(code, 1)
        self.assertFalse(config.load().has_option("general", "provider"))


class TestHistory(TempConfig):
    def test_save_update_delete(self):
        msgs = [{"role": "user", "content": "q", "images": [b"x"]}, {"role": "assistant", "content": "a"}]
        hid = history.save(None, "q", msgs)
        history.save(hid, "q", msgs + [{"role": "user", "content": "more"}])
        entries = history.load()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["messages"][0]["content"], "q [screenshot]")  # images aren't stored
        self.assertEqual(len(entries[0]["messages"]), 3)
        history.delete(hid)
        self.assertEqual(history.load(), [])

    def test_can_be_turned_off(self):
        cfg = config.load()
        cfg.set("general", "history", "off")
        config.save(cfg)
        history.save(None, "q", [{"role": "user", "content": "q"}])
        self.assertEqual(history.load(), [])

    def test_keeps_at_most_max(self):
        with mock.patch.object(history, "MAX", 3):
            for i in range(5):
                history.save(None, f"q{i}", [{"role": "user", "content": "x"}])
        self.assertEqual([e["title"] for e in history.load()], ["q4", "q3", "q2"])


class TestSources(unittest.TestCase):
    ENTRY = {"word": "test", "phonetic": "/tɛst/", "phonetics": [{"audio": "https://x/test-us.mp3"}],
             "meanings": [{"partOfSpeech": "noun", "synonyms": ["trial"],
                           "definitions": [{"definition": "A challenge.", "example": "a test of skill",
                                            "synonyms": ["exam"]}]}]}

    def test_definition(self):
        d = sources.definition(self.ENTRY, "test")
        self.assertEqual(d["phonetic"], "/tɛst/")
        self.assertEqual(d["audio"], ["https://x/test-us.mp3"])
        self.assertEqual(d["meanings"][0]["synonyms"], ["trial", "exam"])
        text = sources.definition_text(d)
        self.assertIn('1. A challenge. ("a test of skill")', text)
        self.assertIn("Synonyms: trial, exam", text)


def fake_embed(_base, texts):
    """Deterministic stand-in for the embedding model: a bag of words over a few topics."""
    topics = ["football", "remodel", "gpu", "career", "pillow"]
    out = []
    for t in texts:
        v = [float(t.lower().count(w)) for w in topics] + [0.01] * (archive.DIMS - len(topics))
        n = sum(x * x for x in v) ** 0.5
        out.append([x / n for x in v])
    return out


class TestArchive(TempConfig):
    def setUp(self):
        super().setUp()
        self.transcripts = os.path.join(self.tmp.name, "projects")
        os.makedirs(os.path.join(self.transcripts, "-home-me-Projects"))
        os.makedirs(os.path.join(self.transcripts, "-home-me--cache-lookup-chat"))
        for p in [mock.patch.object(archive, "TRANSCRIPTS", self.transcripts),
                  mock.patch.object(archive, "STATE", os.path.join(self.tmp.name, "state")),
                  mock.patch.object(archive, "PROFILE", os.path.join(self.tmp.name, "profile.md")),
                  mock.patch.object(archive, "_embed", fake_embed)]:
            p.start()
            self.addCleanup(p.stop)
        self.write("-home-me-Projects/s1.jsonl", [
            {"type": "ai-title", "title": "Fantasy football app"},
            {"type": "user", "cwd": "/home/me/Projects", "timestamp": "2026-11-26T10:00:00Z",
             "message": {"content": "my football league scores interceptions by the next possession"}},
            {"type": "user", "isMeta": True, "message": {"content": "meta noise"}},
            {"type": "user", "message": {"content": "<system-reminder>ignore me</system-reminder>"}},
            {"type": "assistant", "timestamp": "2026-11-26T10:00:05Z", "message": {"content": [
                {"type": "thinking", "thinking": "private"},
                {"type": "text", "text": "Got it: football interceptions cost the QB the next score."},
                {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "content": "secret output"}]}},
        ])
        self.write("-home-me--cache-lookup-chat/q.jsonl", [
            {"type": "user", "message": {"content": "a quick popup question about football"}}])

    def write(self, rel, events):
        import json
        with open(os.path.join(self.transcripts, rel), "w") as f:
            f.write("\n".join(json.dumps(e) for e in events) + "\n")

    def test_reads_only_the_conversation(self):
        title, cwd, turns = archive.read_session(os.path.join(self.transcripts, "-home-me-Projects/s1.jsonl"))
        self.assertEqual(title, "Fantasy football app")
        self.assertEqual([r for _t, r, _x in turns], ["user", "assistant"])
        text = " ".join(x for _t, _r, x in turns)
        for hidden in ("meta noise", "ignore me", "private", "secret output", "ls"):
            self.assertNotIn(hidden, text)

    def test_skips_lookup_chats_own_sessions(self):
        self.assertEqual([os.path.basename(p) for p in archive.sessions()], ["s1.jsonl"])

    def test_index_search_and_notes(self):
        self.assertEqual(archive.update(), (1, 1))
        [(score, chunk)] = archive.search("football scoring", k=3)
        self.assertGreater(score, archive.MIN_SCORE)
        self.assertEqual(chunk["title"], "Fantasy football app")
        self.assertEqual(archive.search("remodel budget"), [])  # nothing relevant
        text, n = archive.relevant_notes("football")
        self.assertEqual(n, 1)
        self.assertIn("Fantasy football app", text)
        self.assertTrue(text.endswith("My question: "))
        self.assertIn("1 excerpts from 1 conversation ·", archive.describe())

    def test_context_can_be_turned_off(self):
        with open(archive.PROFILE, "w") as f:
            f.write("I like football.")
        self.assertIn("I like football.", archive.system_context())
        archive.update()
        cfg = config.load()
        cfg.set("general", "context", "off")
        config.save(cfg)
        self.assertEqual(archive.system_context(), "")
        self.assertEqual(archive.relevant_notes("football"), ("", 0))

    def test_only_local_providers_count_as_local(self):
        local = ["http://localhost:11434/v1", "http://127.0.0.1:1234/v1", "http://192.168.1.20:8000/v1",
                 "http://homelab.local:8000/v1", "http://10.0.0.5/v1"]
        cloud = ["https://api.openai.com/v1", "https://openrouter.ai/api/v1", "http://8.8.8.8/v1"]
        for url in local:
            self.assertTrue(archive.is_local(Provider(pid="x", name="x", type="openai", base_url=url)), url)
        for url in cloud:
            self.assertFalse(archive.is_local(Provider(pid="x", name="x", type="openai", base_url=url)), url)
        self.assertFalse(archive.is_local(Provider.from_preset("claude-code")))


if __name__ == "__main__":
    unittest.main()

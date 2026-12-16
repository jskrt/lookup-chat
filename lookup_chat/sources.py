# SPDX-License-Identifier: MIT
"""Reference sources shown before the AI: the dictionary, Wikipedia and pronunciations.

All functions block; the UI calls them from worker threads.
"""
import json
import os
import urllib.parse
import urllib.request

from gi.repository import GLib

from . import VERSION

DICT_URL = "https://api.dictionaryapi.dev/api/v2/entries/en/"
WIKI_URL = "https://en.wikipedia.org/api/rest_v1/page/summary/"
HEADERS = {"User-Agent": f"lookup-chat/{VERSION} (https://github.com/jskrt/lookup-chat)"}
CACHE = os.path.join(GLib.get_user_cache_dir(), "lookup-chat", "media")


def _get(url, timeout=6):
    with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=timeout) as r:
        return r.read()


def dictionary(word):
    """The first Free Dictionary API entry for `word`, or None."""
    try:
        data = json.loads(_get(DICT_URL + urllib.parse.quote(word.lower())))
    except Exception:
        return None
    return data[0] if isinstance(data, list) and data else None


def definition(entry, word):
    """Pick out what the popup shows: {word, phonetic, audio (urls), meanings: [{pos, defs, synonyms}]}."""
    phonetics = entry.get("phonetics", [])
    meanings = []
    for m in entry.get("meanings", [])[:3]:
        defs = [(d.get("definition", ""), d.get("example", "")) for d in m.get("definitions", [])[:3]]
        synonyms = list(dict.fromkeys(m.get("synonyms", []) +
                                      [s for d in m.get("definitions", []) for s in d.get("synonyms", [])]))
        meanings.append({"pos": m.get("partOfSpeech", ""), "defs": defs, "synonyms": synonyms[:6]})
    return {
        "word": entry.get("word", word),
        "phonetic": entry.get("phonetic") or next((p.get("text") for p in phonetics if p.get("text")), ""),
        "audio": [p["audio"] for p in phonetics if p.get("audio")],
        "meanings": meanings,
    }


def definition_text(d):
    """Plain-text version, for copying and as context for the AI."""
    lines = [d["word"] + (f"  {d['phonetic']}" if d["phonetic"] else "")]
    for m in d["meanings"]:
        lines.append(f"\n{m['pos']}")
        for i, (text, example) in enumerate(m["defs"], 1):
            lines.append(f"{i}. {text}" + (f' ("{example}")' if example else ""))
        if m["synonyms"]:
            lines.append("Synonyms: " + ", ".join(m["synonyms"]))
    return "\n".join(lines)


def wikipedia(title):
    """Wikipedia's summary of an article: {title, extract, url, thumbnail}, or None.

    Skips disambiguation pages and very short stubs."""
    try:
        data = json.loads(_get(WIKI_URL + urllib.parse.quote(title.replace(" ", "_"))))
    except Exception:
        return None
    extract = data.get("extract", "")
    if data.get("type") != "standard" or len(extract) < 80:
        return None
    return {
        "title": data.get("title", title),
        "extract": extract,
        "url": data.get("content_urls", {}).get("desktop", {}).get("page", ""),
        "thumbnail": (data.get("thumbnail") or {}).get("source", ""),
    }


def download(url):
    """Fetch a media file into the cache (once) and return its path, or None."""
    os.makedirs(CACHE, exist_ok=True)
    name = urllib.parse.quote(url, safe="")[-120:]
    path = os.path.join(CACHE, name)
    if not os.path.exists(path):
        try:
            data = _get(url, timeout=10)
        except Exception:
            return None
        with open(path + ".part", "wb") as f:
            f.write(data)
        os.replace(path + ".part", path)
    return path


def pronunciation(word, dictionary_audio=()):
    """A local audio file of `word` being spoken, or None.

    Tries Wikimedia Commons recordings (US, then UK), then the dictionary's own links,
    which are often missing. The caller falls back to speech synthesis."""
    commons = "https://commons.wikimedia.org/wiki/Special:FilePath/"
    w = urllib.parse.quote(word.lower())
    for url in [f"{commons}En-us-{w}.ogg", f"{commons}En-uk-{w}.ogg", *dictionary_audio]:
        path = download(url)
        if path:
            return path
    return None

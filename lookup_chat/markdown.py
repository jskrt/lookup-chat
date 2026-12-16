# SPDX-License-Identifier: MIT
"""Turn the Markdown models write into blocks the popup can show.

render(text) -> [("text", pango_markup) | ("code", code, language)]

Handles fenced code blocks (also unfinished ones while an answer is streaming),
inline code, bold, italics, bullet and numbered lists, headings (as bold lines)
and [links](url). Everything else is shown as plain, escaped text.
"""
import re

from gi.repository import GLib

FENCE = re.compile(r"^```\s*([\w+#.-]*)\s*$")


def _inline(text):
    text = GLib.markup_escape_text(text)
    # Protect inline code from the other rules.
    codes = []

    def keep(m):
        codes.append(m.group(1))
        return f"\x00{len(codes) - 1}\x00"

    text = re.sub(r"`([^`\n]+)`", keep, text)
    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"__(.+?)__", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])", r"<i>\1</i>", text)
    text = re.sub(r"(?<![\w_])_(?=\S)([^_\n]+?)(?<=\S)_(?![\w_])", r"<i>\1</i>", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: f"<tt>{codes[int(m.group(1))]}</tt>", text)


def _line(line):
    if m := re.match(r"^\s*#{1,6}\s+(.*)$", line):
        return f"<b>{_inline(m.group(1))}</b>"
    if m := re.match(r"^(\s*)[-*+]\s+(.*)$", line):
        return f"{'  ' * (len(m.group(1)) // 2)}•  {_inline(m.group(2))}"
    if m := re.match(r"^(\s*)(\d+)[.)]\s+(.*)$", line):
        return f"{'  ' * (len(m.group(1)) // 2)}{m.group(2)}.  {_inline(m.group(3))}"
    if re.match(r"^\s*([-*_])\s*\1\s*\1[\s\1]*$", line):
        return "―――"
    return _inline(line)


def render(text):
    blocks, para, code, lang = [], [], None, ""

    def flush_para():
        if para:
            joined = "\n".join(_line(line) for line in para).strip("\n")
            if joined:
                blocks.append(("text", joined))
            para.clear()

    for line in text.strip("\n").split("\n"):
        fence = FENCE.match(line.strip())
        if code is None and fence:
            flush_para()
            code, lang = [], fence.group(1)
        elif code is not None and line.strip() == "```":
            blocks.append(("code", "\n".join(code), lang))
            code = None
        elif code is not None:
            code.append(line)
        else:
            para.append(line)
    if code is not None:  # unfinished block while streaming
        blocks.append(("code", "\n".join(code), lang))
    flush_para()
    return blocks or [("text", "")]


def to_plain(text):
    """The answer as plain text for copying (Markdown markers removed, code kept)."""
    out = []
    for kind, *rest in render(text):
        if kind == "code":
            out.append(rest[0])
        else:
            out.append(re.sub(r"<[^>]+>", "", rest[0]).replace("&lt;", "<").replace("&gt;", ">")
                       .replace("&amp;", "&").replace("&quot;", '"').replace("&apos;", "'"))
    return "\n\n".join(out)

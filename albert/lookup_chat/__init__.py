# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
# Albert launcher plugin for lookup-chat: "ai <question>" opens the chat popup
# with your configured AI provider (lookup-chat --setup).

import shutil
from pathlib import Path

from albert import *

md_iid = "5.0"
md_version = "1.1"
md_name = "Lookup Chat"
md_description = "Ask an AI a question or start a chat (lookup-chat)"
md_license = "MIT"
md_url = "https://github.com/jskrt/lookup-chat"
md_authors = ["@jskrt"]

LOOKUP = shutil.which("lookup-chat") or str(Path.home() / ".local/bin/lookup-chat")


class Plugin(PluginInstance, GeneratorQueryHandler):

    def __init__(self):
        PluginInstance.__init__(self)
        GeneratorQueryHandler.__init__(self)

    def synopsis(self, query):
        return "<question>"

    def defaultTrigger(self):
        return "ai "

    def items(self, ctx):
        q = ctx.query.strip()
        icon = lambda: Icon.theme("dialog-question-symbolic")
        if not q:
            yield [StandardItem(
                id=self.id(),
                text="Start a chat",
                subtext="Enter: chat popup · Alt+Enter: Claude Code in a terminal",
                icon_factory=icon,
                actions=[
                    Action("chat", "Start chat", lambda: runDetachedProcess([LOOKUP, "--chat"])),
                    Action("code", "Start Claude Code in a terminal", lambda: runDetachedProcess([LOOKUP, "--code"])),
                ],
            )]
            return
        yield [StandardItem(
            id=self.id(),
            text=q,
            subtext="Enter: ask · Alt+Enter: Claude Code in a terminal",
            icon_factory=icon,
            actions=[
                Action("ask", "Ask", lambda q=q: runDetachedProcess([LOOKUP, "--ask", q])),
                Action("code", "Ask Claude Code in a terminal", lambda q=q: runDetachedProcess([LOOKUP, "--code", q])),
            ],
        )]

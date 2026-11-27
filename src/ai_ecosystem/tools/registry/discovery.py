"""Bounded, registry-owned tool retrieval for connected capabilities.

Descriptions are used only for ranking. A match exposes a schema to the model;
execution still requires the normal ToolRunner authorization path.
"""

from __future__ import annotations

import re

from ai_ecosystem.core.models.domain import Tool


_STOP = {"a", "an", "and", "can", "do", "for", "from", "i", "in", "is", "me", "my",
         "of", "on", "please", "the", "this", "to", "with", "you"}
_CATEGORIES = {
    "filesystem": {"file", "files", "folder", "folders", "directory", "directories",
                   "path", "paths", "download", "downloads", "document", "documents"},
    "web": {"web", "internet", "online", "website", "websites", "browse", "research"},
    "calendar": {"calendar", "meeting", "meetings", "event", "events", "schedule"},
    "mail": {"mail", "email", "emails", "inbox", "message", "messages"},
    "git": {"git", "commit", "commits", "branch", "branches", "repository"},
    "terminal": {"terminal", "shell", "command", "commands", "execute"},
    "notes": {"notes", "note", "obsidian", "vault"},
}
_READ_ACTIONS = {"read", "list", "search", "find", "get", "status", "fetch", "query", "lookup", "inspect"}
_WRITE_ACTIONS = {"write", "edit", "delete", "remove", "create", "update", "execute", "run",
                  "send", "trade", "publish", "post", "move", "rename"}


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.casefold())) - _STOP


def relevance(query: str, tool: Tool) -> int:
    wanted = _tokens(query)
    if not wanted:
        return 0
    name = _tokens(tool.name)
    description = _tokens(tool.description)
    capabilities = _tokens(" ".join(tool.capabilities))
    score = 4 * len(wanted & name) + len(wanted & description) + 2 * len(wanted & capabilities)
    tool_words = name | description | capabilities
    for category, aliases in _CATEGORIES.items():
        if wanted & aliases and (category in tool_words or tool_words & aliases):
            score += 5
    return score


def related_tools(query: str, tools: list[Tool], limit: int = 8) -> list[Tool]:
    ranked = sorted(tools, key=lambda tool: (-relevance(query, tool), tool.name))
    return [tool for tool in ranked if relevance(query, tool) > 0][:limit]


def initial_mcp_tools(query: str, tools: list[Tool], limit: int = 3) -> list[Tool]:
    """Offer only strongly related, already connected MCP tools on round one."""
    candidates = [
        tool for tool in tools if tool.name.startswith("mcp.")
        and _tokens(tool.name) & _READ_ACTIONS
        and not _tokens(tool.name) & _WRITE_ACTIONS
    ]
    matches = related_tools(query, candidates, limit)
    return [tool for tool in matches if relevance(query, tool) >= 5]

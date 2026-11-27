"""Trusted, narrow evidence obligations for explicit retrieval requests.

These obligations never authorize a tool. They only prevent an unsupported
answer from being recorded as completed when a relevant tool was offered.
"""

from __future__ import annotations

from dataclasses import dataclass

from ai_ecosystem.core.models.domain import Tool
from ai_ecosystem.tools.local.file_search import FILE_SEARCH
from ai_ecosystem.tools.mcp.config import FILESYSTEM_SEARCH_CAPABILITY


@dataclass(frozen=True)
class EvidenceRequirement:
    kind: str
    repair: str
    failure: str

    def accepts(self, tool: Tool) -> bool:
        if self.kind == "web_search":
            return tool.name == "web.search"
        return tool.name == FILE_SEARCH or FILESYSTEM_SEARCH_CAPABILITY in tool.capabilities


WEB_SEARCH = EvidenceRequirement(
    "web_search",
    "The user explicitly requested a web search, but no successful web.search observation exists. "
    "Choose a relevant exposed web.search tool and formulate a concrete subject query. "
    "The runtime will request approval. If search cannot be used, explain the limitation without claiming research.",
    "The requested web search was not observed. No web research result can be claimed.",
)

FILE_LOOKUP = EvidenceRequirement(
    "file_lookup",
    "A file search tool is available for this task, but no successful file search was observed. "
    "Choose a relevant exposed search tool and propose a useful filename query. "
    "The runtime will request approval. If search cannot be used, explain why without claiming a search.",
    "The requested file search was not observed. No file location can be claimed.",
)


def required_evidence(
    *, file_lookup: bool, public_lookup: bool, catalog: list[Tool],
    search_scopes: list[dict], depth: int,
) -> EvidenceRequirement | None:
    if depth:
        return None
    if public_lookup:
        return WEB_SEARCH
    if file_lookup and (search_scopes or any(
        FILESYSTEM_SEARCH_CAPABILITY in tool.capabilities for tool in catalog
    )):
        return FILE_LOOKUP
    return None

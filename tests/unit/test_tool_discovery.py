from ai_ecosystem.core.models.domain import Tool
from ai_ecosystem.tools.registry.discovery import initial_mcp_tools, related_tools


def test_related_mcp_tool_surfaces_among_many_distractors():
    tools = [Tool(name=f"mcp.misc.tool_{index}", description="Unrelated utility")
             for index in range(30)]
    calendar = Tool(name="mcp.calendar.search_events",
                    description="Find meetings and event agendas in the calendar")
    tools.append(calendar)
    assert related_tools("Find my meeting agenda", tools)[0].name == calendar.name
    assert [tool.name for tool in initial_mcp_tools("Find my meeting agenda", tools)] == [calendar.name]
    assert initial_mcp_tools("Hello", tools) == []


def test_file_synonyms_retrieve_filesystem_search_without_authorizing_it():
    tools = [
        Tool(name="mcp.filesystem.search_files", description="Search allowed directories by filename"),
        Tool(name="mcp.finance.trade", description="Place a trade"),
        Tool(name="mcp.filesystem.write_file", description="Write an allowed file"),
    ]
    assert initial_mcp_tools("Locate the training config in Downloads", tools)[0].name == tools[0].name
    assert all(tool.name != tools[2].name for tool in initial_mcp_tools("Locate the training config in Downloads", tools))

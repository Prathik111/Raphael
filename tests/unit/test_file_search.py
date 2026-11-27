import os
import time

import pytest

from ai_ecosystem.core.config import AppConfig
from ai_ecosystem.interface.serve import build_stack
from ai_ecosystem.tools.local import file_search


def test_builtin_search_returns_names_only_and_rejects_removed_scope(tmp_path):
    folder = tmp_path / "Downloads"
    nested = folder / "installers"
    nested.mkdir(parents=True)
    match = nested / "Training2Setup.exe"
    match.write_text("fixture bytes must never enter tool output", encoding="utf-8")
    (folder / "Training2Setup.txt").touch()
    (folder / ".Training2Hidden.exe").touch()
    stack = build_stack(AppConfig(db_path=str(tmp_path / "state.db"), api_port=0),
                        workspace=str(tmp_path / "workspace"))
    try:
        assert stack.api.file_search_settings() == {"folders": []}
        assert stack.api.file_search_settings({"folders": [str(folder)]}) == {"folders": [str(folder)]}
        search = file_search.LocalFileSearch(stack.runtime.db)
        key = search.scopes()[0]["folder_id"]
        query = {"folder_id": key, "query": "training2", "extension": "exe"}
        assert search.search(query).output == {"paths": [str(match)], "similar_paths": [], "partial": False}
        typo = search.search({**query, "query": "trsining2"}).output
        assert typo == {"paths": [], "similar_paths": [str(match)], "partial": False}
        assert not search.search({**query, "query": "../training2"}).success
        search.configure({"folders": []})
        assert not search.search(query).success
    finally:
        stack.dispatcher.shutdown()
        stack.mcp.close()
        stack.runtime.shutdown()


def test_builtin_search_rejects_folder_replacement_and_does_not_follow_links(tmp_path):
    folder = tmp_path / "allowed"
    folder.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "needle.txt").touch()
    stack = build_stack(AppConfig(db_path=str(tmp_path / "state.db"), api_port=0),
                        workspace=str(tmp_path / "workspace"))
    try:
        search = file_search.LocalFileSearch(stack.runtime.db)
        with pytest.raises(ValueError):
            search.configure({"folders": [folder.anchor]})
        search.configure({"folders": [str(folder)]})
        query = {"folder_id": search.scopes()[0]["folder_id"], "query": "needle"}
        try:
            os.symlink(outside, folder / "redirect", target_is_directory=True)
        except OSError:
            pass  # Windows may require developer mode for symlink creation.
        assert search.search(query).output["paths"] == []
        folder.rename(tmp_path / "original")
        folder.mkdir()
        (folder / "needle.txt").touch()
        assert not search.search(query).success
    finally:
        stack.dispatcher.shutdown()
        stack.mcp.close()
        stack.runtime.shutdown()


@pytest.mark.parametrize("goal, filename, approved", [
    ("Search the Downloads folder for trsining2 exe", "Training2Setup.exe", True),
    ("find seb file in my pc", "Training2.seb", True),
    ("find seb file in my pc", "Training2.seb", False),
])
def test_builtin_file_lookup_uses_toolrunner_approval_without_mcp(
    tmp_path, monkeypatch, goal, filename, approved,
):
    import json

    import ai_ecosystem.interface.serve as serve
    from ai_ecosystem.intelligence import MockModelProvider
    from ai_ecosystem.intelligence.models.providers import ModelResponse

    folder = tmp_path / "Downloads"
    folder.mkdir()
    found = folder / filename
    found.touch()
    observed = []
    original = file_search.LocalFileSearch.search

    def search(self, arguments):
        observed.append(arguments)
        return original(self, arguments)

    monkeypatch.setattr(file_search.LocalFileSearch, "search", search)

    def model(request):
        payload = request.model_dump_json()
        if observed:
            assert filename in payload
            return ModelResponse(text=json.dumps({"kind": "answer", "answer": str(found)}))
        assert file_search.FILE_SEARCH in payload and folder_id in payload
        return ModelResponse(text=json.dumps({
            "kind": "tool", "tool": file_search.FILE_SEARCH,
            "arguments": {"folder_id": folder_id, "query": "trsining2" if "trsining2" in goal else "seb",
                          "extension": "exe" if "trsining2" in goal else "seb"},
        }))

    provider = MockModelProvider("builtin-file-fixture", handler=model)
    router = serve.ModelRouter()
    router.register(provider, serve.ProviderProfile(provider_id=provider.provider_id, local=True))
    monkeypatch.setattr(serve, "build_router", lambda: (router, [provider], True))
    stack = build_stack(AppConfig(db_path=str(tmp_path / "state.db"), api_port=0),
                        workspace=str(tmp_path / "workspace"))
    try:
        assert stack.mcp.list() == {"servers": []}
        stack.api.file_search_settings({"folders": [str(folder)]})
        folder_id = file_search.LocalFileSearch(stack.runtime.db).scopes()[0]["folder_id"]
        task = stack.api.create_task(goal)["task_id"]
        deadline = time.monotonic() + 10
        while not (pending := stack.api.list_approvals()) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert pending and pending[0]["tool"] == file_search.FILE_SEARCH, stack.api.get_task_result(task)
        assert observed == []
        stack.api.decide_approval(pending[0]["id"], approved)
        deadline = time.monotonic() + 10
        while stack.api.get_task(task)["state"] not in {"COMPLETED", "FAILED"} and time.monotonic() < deadline:
            time.sleep(0.05)
        assert stack.api.get_task(task)["state"] == ("COMPLETED" if approved else "FAILED")
        result = stack.api.get_task_result(task)
        assert (str(found) in result["reply"]) is approved
        assert len(observed) == int(approved)
        if "seb" in goal and approved:
            assert observed[0]["query"] == "seb"
        assert result["inference_attempts"]
        assert result["model_rounds"] >= 1
    finally:
        stack.dispatcher.shutdown()
        stack.mcp.close()
        stack.runtime.shutdown()


def test_model_that_ignores_available_file_tool_gets_one_repair_then_fails(tmp_path, monkeypatch):
    import json

    import ai_ecosystem.interface.serve as serve
    from ai_ecosystem.intelligence import MockModelProvider
    from ai_ecosystem.intelligence.models.providers import ModelResponse

    attempts = []

    def model(request):
        attempts.append(request)
        return ModelResponse(text=json.dumps({
            "kind": "answer", "answer": "I cannot access files on your computer.",
        }))

    provider = MockModelProvider("file-refusal-fixture", handler=model)
    router = serve.ModelRouter()
    router.register(provider, serve.ProviderProfile(provider_id=provider.provider_id, local=True))
    monkeypatch.setattr(serve, "build_router", lambda: (router, [provider], True))
    folder = tmp_path / "Downloads"
    folder.mkdir()
    stack = build_stack(AppConfig(db_path=str(tmp_path / "state.db"), api_port=0),
                        workspace=str(tmp_path / "workspace"))
    try:
        stack.api.file_search_settings({"folders": [str(folder)]})
        task = stack.api.create_task("find seb file in my pc")["task_id"]
        deadline = time.monotonic() + 10
        while stack.api.get_task(task)["state"] not in {"COMPLETED", "FAILED"} and time.monotonic() < deadline:
            time.sleep(0.05)
        result = stack.api.get_task_result(task)
        assert result["status"] == "FAILED"
        assert "requested file search was not observed" in result["reply"]
        assert len(attempts) == 2
        assert stack.api.list_approvals() == []
        assert result["tool_call_count"] == 0
    finally:
        stack.dispatcher.shutdown()
        stack.mcp.close()
        stack.runtime.shutdown()

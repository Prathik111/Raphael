import pytest

from ai_ecosystem.core.runtime import AgentRuntime


def test_checkpoints_detect_changes_without_exposing_backed_up_content(tmp_path):
    from ai_ecosystem.agent.orchestrator.checkpoints import WorkspaceCheckpoints
    runtime = AgentRuntime(":memory:")
    task, _ = runtime.manager.create_task("Fixture", "edit selected file")
    path = tmp_path / "report.txt"
    path.write_text("original fixture")
    checkpoints = WorkspaceCheckpoints(runtime, str(tmp_path))
    try:
        checkpoints.capture(task.id, ["report.txt"])
        path.write_text("edited fixture")
        checkpoints.finish(task.id)
        rows = checkpoints.list(task.id)
        assert len(rows) == 1 and rows[0]["changed"]
        assert "original fixture" not in str(rows) and "before" not in rows[0]
        context = runtime.manager.get_context(task.id)
        assert context.metadata["workspace_checkpoints"][0]["after_hash"]
    finally:
        runtime.shutdown()


@pytest.mark.parametrize("path", ["../outside", ".env", "api_credential", ".git/config", "api_credential.", "api_credential ", ".git./config", "CON", "NUL.txt"])
def test_checkpoints_reject_escape_and_credential_paths_before_read(tmp_path, path):
    from ai_ecosystem.agent.orchestrator.checkpoints import WorkspaceCheckpoints
    runtime = AgentRuntime(":memory:")
    task, _ = runtime.manager.create_task("Fixture", "edit")
    try:
        with pytest.raises(ValueError):
            WorkspaceCheckpoints(runtime, str(tmp_path)).capture(task.id, [path])
    finally:
        runtime.shutdown()

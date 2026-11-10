"""Local Obsidian notes remain confined, bounded and untrusted."""
import pytest

from ai_ecosystem.core.persistence import Database
from ai_ecosystem.personalization.memory.obsidian import ObsidianVault


@pytest.fixture
def vault(tmp_path):
    db = Database(":memory:")
    db.migrate()
    root = tmp_path / "vault"
    root.mkdir()
    (root / ".obsidian").mkdir()
    (root / ".obsidian" / "secrets.md").write_text("private plugin settings", encoding="utf-8")
    (root / "Project.md").write_text("# Project\nOur project uses Python. [[Roadmap]] #work", encoding="utf-8")
    service = ObsidianVault(db)
    service.configure({"enabled": True, "vault_path": str(root)})
    yield service, root, db
    db.close()


def test_vault_search_read_and_restart_preserve_markdown_as_untrusted_data(vault):
    service, _, db = vault
    identity = service.settings()["vault_id"]
    found = service.search(identity, "Python")
    assert found["notes"][0]["path"] == "Project.md"
    note = ObsidianVault(db).read(identity, "Project.md")
    assert "[[Roadmap]]" in note["content"] and "untrusted" in note["trust"]
    assert len(note["sha256"]) == 64


@pytest.mark.parametrize("path", ["../outside.md", ".obsidian/secrets.md", "C:/private.md", "Project.md:stream", "Project.md. ", "not-markdown.txt"])
def test_vault_rejects_traversal_configuration_and_windows_aliases(vault, path):
    service, _, _ = vault
    with pytest.raises((ValueError, OSError)):
        service.read(service.settings()["vault_id"], path)


def test_vault_disable_and_reconfiguration_revoke_old_request_identity(vault):
    service, root, _ = vault
    old = service.settings()["vault_id"]
    service.configure({"enabled": False, "vault_path": str(root)})
    with pytest.raises(ValueError):
        service.read(old, "Project.md")
    service.configure({"enabled": True, "vault_path": str(root)})
    with pytest.raises(ValueError):
        service.read(old, "Project.md")


def test_vault_never_returns_credentials_or_oversized_notes(vault):
    service, root, _ = vault
    identity = service.settings()["vault_id"]
    (root / "credential.md").write_text("sk-" + "x" * 30, encoding="utf-8")
    (root / "huge.md").write_text("x" * 70000, encoding="utf-8")
    for path in ("credential.md", "huge.md"):
        with pytest.raises(ValueError):
            service.read(identity, path)
    assert not service.search(identity, "xxxx")["notes"]


def test_vault_symlink_cannot_read_outside_selected_root(vault, tmp_path):
    service, root, _ = vault
    outside = tmp_path / "outside.md"
    outside.write_text("private content", encoding="utf-8")
    try:
        (root / "alias.md").symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks require Windows privileges")
    with pytest.raises((ValueError, OSError)):
        service.read(service.settings()["vault_id"], "alias.md")


def test_hardlinked_note_cannot_alias_external_private_file(vault, tmp_path):
    import os
    service, root, _ = vault
    outside = tmp_path / "outside.md"
    outside.write_text("private hardlink target", encoding="utf-8")
    try:
        os.link(outside, root / "linked.md")
    except OSError:
        pytest.skip("Hardlink creation unavailable")
    with pytest.raises(ValueError):
        service.read(service.settings()["vault_id"], "linked.md")


def test_vault_root_replacement_between_validation_and_open_is_refused(vault, monkeypatch):
    service, root, _ = vault
    from ai_ecosystem.security.file_snapshot import read_snapshot
    def swap(*args, **kwargs):
        moved = root.parent / "original-vault"
        assert moved.parent == root.parent
        root.rename(moved)
        root.mkdir()
        (root / "Project.md").write_text("replacement directory content", encoding="utf-8")
        return read_snapshot(*args, **kwargs)
    monkeypatch.setattr("ai_ecosystem.personalization.memory.obsidian.read_snapshot", swap)
    with pytest.raises(ValueError):
        service.read(service.settings()["vault_id"], "Project.md")


def test_canonical_local_volume_check_is_required_before_enabling(vault, monkeypatch):
    service, root, _ = vault
    def remote(_root):
        raise ValueError("Mapped network volume")
    monkeypatch.setattr("ai_ecosystem.personalization.memory.obsidian.require_local_path", remote)
    with pytest.raises(ValueError):
        service.configure({"enabled": True, "vault_path": str(root)})


def test_search_supports_short_terms_and_unicode_and_reports_scan_limit(vault):
    service, root, _ = vault
    identity = service.settings()["vault_id"]
    (root / "Research.md").write_text("# AI\n人工智能 research notes", encoding="utf-8")
    assert [row["path"] for row in service.search(identity, "AI")["notes"]] == ["Research.md"]
    assert service.search(identity, "人工智能")["notes"][0]["path"] == "Research.md"
    for i in range(205):
        (root / f"Note{i:03}.md").write_text("bounded notebook", encoding="utf-8")
    results = service.search(identity, "notebook")
    assert results["scanned"] == 200 and results["truncated"]
    assert len(results["notes"]) == 10

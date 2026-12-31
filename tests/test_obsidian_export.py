import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier
from uuid import uuid4

import pytest
import yaml

from app.schemas import LinkRead
from app.services import obsidian
from app.services.obsidian import ObsidianUnavailable, ObsidianWriteError, export_link_to_obsidian


@pytest.fixture
def link():
    now = datetime.now(timezone.utc)
    return LinkRead(
        id=uuid4(),
        url="https://docs.python.org/3/?ver=1#tutorial",
        domain="docs.python.org",
        status="para_ler",
        link_type="tecnico",
        created_at=now,
        updated_at=now,
        title='Café: "guia" #1\n---\nSegunda linha',
        description='Descrição: "teste" # exemplo\n- segunda linha',
    )


def load_frontmatter(note):
    lines = note.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "---"
    end = lines.index("---", 1)
    return yaml.safe_load("\n".join(lines[1:end]))


def test_export_uses_stable_uuid_and_valid_yaml_for_special_text(tmp_path, link):
    result = export_link_to_obsidian(link, str(tmp_path))
    assert result.exported and result.reason is None
    assert result.path == f"0-Inbox/Links/{link.id}.md"

    note = tmp_path / result.path
    frontmatter = load_frontmatter(note)
    assert frontmatter == {
        "id": str(link.id),
        "title": link.title,
        "url": link.url,
        "type": "tecnico",
        "status": "para_ler",
        "tags": ["linkflow"],
        "captured_at": link.created_at.isoformat(),
        "description": link.description,
    }
    assert "Café" in note.read_text()
    assert list(note.parent.iterdir()) == [note]


def test_falls_back_to_domain_and_never_overwrites_manual_edits(tmp_path, link):
    result = export_link_to_obsidian(link.model_copy(update={"title": " "}), str(tmp_path))
    note = tmp_path / result.path
    assert load_frontmatter(note)["title"] == link.domain
    with note.open("a") as stream:
        stream.write("\nMinha edição manual.\n")
    original = note.read_bytes()
    mtime = note.stat().st_mtime_ns
    repeated = export_link_to_obsidian(link, str(tmp_path))
    assert not repeated.exported and repeated.reason == "already_exists"
    assert repeated.path == result.path
    assert note.read_bytes() == original and note.stat().st_mtime_ns == mtime


def test_simultaneous_exports_publish_exactly_one_note(tmp_path, link, monkeypatch):
    ready = Barrier(2, timeout=5)
    original = obsidian._publish_note

    def publish(*args):
        ready.wait()
        return original(*args)

    monkeypatch.setattr(obsidian, "_publish_note", publish)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(export_link_to_obsidian, link, str(tmp_path)) for _ in range(2)]
        results = [future.result(timeout=8) for future in futures]
    assert sorted(result.exported for result in results) == [False, True]
    assert {result.reason for result in results} == {None, "already_exists"}
    note = tmp_path / results[0].path
    assert load_frontmatter(note)["id"] == str(link.id)
    assert list(note.parent.iterdir()) == [note]


@pytest.mark.parametrize("symlink_at", ["vault", "inbox", "links", "note"])
def test_refuses_symlink_destinations_without_touching_target(tmp_path, link, symlink_at):
    outside = tmp_path / "outside"
    outside.mkdir()
    external = outside / "manual.md"
    external.write_text("Não tocar.")
    vault = tmp_path / "vault"
    inbox = vault / "0-Inbox"
    notes = inbox / "Links"
    if symlink_at == "vault":
        vault.symlink_to(outside, target_is_directory=True)
    elif symlink_at == "inbox":
        vault.mkdir()
        inbox.symlink_to(outside, target_is_directory=True)
    elif symlink_at == "links":
        inbox.mkdir(parents=True)
        notes.symlink_to(outside, target_is_directory=True)
    else:
        notes.mkdir(parents=True)
        (notes / f"{link.id}.md").symlink_to(external)
    with pytest.raises(ObsidianUnavailable):
        export_link_to_obsidian(link, str(vault))
    assert external.read_text() == "Não tocar."
    assert list(outside.iterdir()) == [external]


def test_invalid_uuid_is_refused_in_service_before_any_write(tmp_path, link):
    malformed = link.model_copy(update={"id": "../../fuga"})
    with pytest.raises(ObsidianWriteError, match="UUID"):
        export_link_to_obsidian(malformed, str(tmp_path))
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("vault_path", [None, "", "cofre/relativo", "/"])
def test_requires_configured_absolute_vault(link, vault_path):
    with pytest.raises(ObsidianUnavailable):
        export_link_to_obsidian(link, vault_path)


def test_failure_before_publication_leaves_no_partial_or_temporary_note(tmp_path, link, monkeypatch):
    def fail_fsync(_):
        raise OSError("simulated write failure")

    monkeypatch.setattr(os, "fsync", fail_fsync)
    with pytest.raises(ObsidianWriteError):
        export_link_to_obsidian(link, str(tmp_path))
    assert list((tmp_path / "0-Inbox" / "Links").iterdir()) == []

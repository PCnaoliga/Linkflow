import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from html import escape
from pathlib import Path, PurePosixPath
from uuid import UUID, uuid4

import yaml

from app.schemas import LinkRead, ObsidianExportResult


NOTE_DIRECTORY = PurePosixPath("0-Inbox", "Links")


class ObsidianUnavailable(RuntimeError):
    pass


class ObsidianWriteError(RuntimeError):
    pass


@contextmanager
def _directory(path: str | Path, *, parent_fd: int | None = None) -> Iterator[int]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    except OSError:
        raise ObsidianUnavailable("Diretório do cofre ausente, inacessível ou inseguro.") from None
    try:
        yield fd
    finally:
        os.close(fd)


def _make_directory(parent_fd: int, name: str) -> None:
    try:
        os.mkdir(name, mode=0o700, dir_fd=parent_fd)
    except FileExistsError:
        pass


@contextmanager
def _note_directory(vault: Path) -> Iterator[int]:
    inbox, links = NOTE_DIRECTORY.parts
    with _directory(vault) as root_fd:
        _make_directory(root_fd, inbox)
        with _directory(inbox, parent_fd=root_fd) as inbox_fd:
            _make_directory(inbox_fd, links)
            with _directory(links, parent_fd=inbox_fd) as links_fd:
                yield links_fd


def _existing_note(directory_fd: int, filename: str) -> bool:
    try:
        info = os.stat(filename, dir_fd=directory_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode):
        raise ObsidianUnavailable("O destino da nota não é um arquivo regular.")
    return True


def _render_note(link: LinkRead) -> str:
    title = link.title if link.title and link.title.strip() else link.domain
    metadata = {
        "id": str(link.id),
        "title": title,
        "url": link.url,
        "type": link.link_type,
        "status": link.status,
        "tags": ["linkflow"],
        "captured_at": link.created_at.isoformat(),
    }
    if link.description:
        metadata["description"] = link.description
    if link.ai_summary:
        metadata["ai_summary"] = link.ai_summary

    frontmatter = yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False)
    heading = re.sub(r"([\\`*_{}\[\]#!])", r"\\\1", escape(" ".join(title.split()), quote=False))
    # A captura não admite esses caracteres na URL. Se houver dados legados inválidos,
    # mantenha a URL no YAML sem interpolá-la no corpo Markdown.
    original = f"- **Link original:** <{link.url}>\n\n" if not any(
        char.isspace() or char in "<>" for char in link.url
    ) else ""
    return f"---\n{frontmatter}---\n\n# {heading}\n\n{original}## Anotações\n"


def _publish_note(directory_fd: int, filename: str, content: str) -> bool:
    temporary = f".linkflow-{uuid4().hex}.tmp"
    fd = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600,
        dir_fd=directory_fd,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            # Ao contrário de os.replace, a publicação falha se outro processo criou a nota.
            os.link(
                temporary, filename, src_dir_fd=directory_fd, dst_dir_fd=directory_fd,
                follow_symlinks=False,
            )
        except FileExistsError:
            _existing_note(directory_fd, filename)
            return False
    finally:
        os.unlink(temporary, dir_fd=directory_fd)
    os.fsync(directory_fd)
    return True


def export_link_to_obsidian(link: LinkRead, vault_path: str | None) -> ObsidianExportResult:
    if not vault_path or not vault_path.strip():
        raise ObsidianUnavailable("Configure OBSIDIAN_VAULT_PATH para exportar uma nota.")
    if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
        raise ObsidianUnavailable("Este sistema não oferece a proteção de caminho exigida.")
    try:
        vault = Path(vault_path).expanduser()
    except (ValueError, RuntimeError):
        raise ObsidianUnavailable("OBSIDIAN_VAULT_PATH não é um diretório válido.") from None
    if not vault.is_absolute() or vault == Path(vault.anchor) or ".." in vault.parts:
        raise ObsidianUnavailable("OBSIDIAN_VAULT_PATH deve ser um caminho absoluto do cofre.")
    if not isinstance(link.id, UUID):
        raise ObsidianWriteError("O link não tem um UUID válido para exportação.")

    filename = f"{link.id}.md"
    try:
        with _note_directory(vault) as directory_fd:
            exported = not _existing_note(directory_fd, filename) and _publish_note(
                directory_fd, filename, _render_note(link)
            )
    except ValueError:
        raise ObsidianUnavailable("OBSIDIAN_VAULT_PATH não é um diretório válido.") from None
    except OSError:
        raise ObsidianWriteError("Não foi possível gravar a nota com segurança.") from None
    return ObsidianExportResult(
        exported=exported,
        path=str(NOTE_DIRECTORY / filename),
        reason=None if exported else "already_exists",
    )

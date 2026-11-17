"""Walk roots, diff against the catalog, and process what changed.

The sweep is the correctness mechanism: a full metadata walk of ~200k files
costs about a second on this machine, so it runs on a timer and inotify is only
an accelerator. Work is derived from the diff each time, which is why a crashed
run simply resumes on the next sweep.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

from winnie_index import sensitive
from winnie_index.chunker import chunk_markdown
from winnie_index.config import Config, Root
from winnie_index.db import get_meta, set_meta
from winnie_index.decode import BinaryFile, DecodeError, decode_bytes
from winnie_index.tokenize import tokenize

EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "dist",
        "build",
        "target",
        ".gradle",
        ".cache",
        "__pycache__",
        ".direnv",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
        ".idea",
        ".vscode",
    }
)
EXCLUDED_FILE_GLOBS = ("*.min.*", "*.lock", "package-lock.json", "pnpm-lock.yaml")


@dataclass(frozen=True)
class FileEntry:
    rel_path: str
    path: Path
    size: int
    mtime_ns: int
    ino: int
    dev: int


@dataclass
class Stats:
    roots: int = 0
    seen: int = 0
    added: int = 0
    changed: int = 0
    unchanged: int = 0
    renamed: int = 0
    deleted: int = 0
    failed: int = 0
    sealed: int = 0
    chunks: int = 0
    bytes_read: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "roots": self.roots,
            "seen": self.seen,
            "added": self.added,
            "changed": self.changed,
            "unchanged": self.unchanged,
            "renamed": self.renamed,
            "deleted": self.deleted,
            "failed": self.failed,
            "sealed": self.sealed,
            "chunks": self.chunks,
            "bytes_read": self.bytes_read,
        }


def _excluded_dir(relative: str, name: str, root: Root) -> bool:
    if name in EXCLUDED_DIRS:
        return True
    for pattern in root.exclude:
        if fnmatch.fnmatch(relative, pattern):
            return True
    return False


def _wanted(relative: str, name: str, root: Root, prose_ext: frozenset[str]) -> bool:
    if Path(name).suffix.lower().lstrip(".") not in prose_ext:
        return False
    for pattern in EXCLUDED_FILE_GLOBS:
        if fnmatch.fnmatch(name, pattern):
            return False
    for pattern in root.exclude:
        if fnmatch.fnmatch(relative, pattern):
            return False
    if root.include:
        return any(fnmatch.fnmatch(relative, pattern) for pattern in root.include)
    return True


def iter_files(root: Root, prose_ext: frozenset[str]) -> Iterator[FileEntry]:
    """Yield regular files under ``root`` without following symlinks."""
    base = root.path
    stack = [base]
    while stack:
        directory = stack.pop()
        try:
            entries = list(os.scandir(directory))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    relative = os.path.relpath(entry.path, base).replace(os.sep, "/")
                    if not _excluded_dir(relative, entry.name, root):
                        stack.append(Path(entry.path))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                relative = os.path.relpath(entry.path, base).replace(os.sep, "/")
                if not _wanted(relative, entry.name, root, prose_ext):
                    continue
                stat = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            yield FileEntry(
                rel_path=relative,
                path=Path(entry.path),
                size=stat.st_size,
                mtime_ns=stat.st_mtime_ns,
                ino=stat.st_ino,
                dev=stat.st_dev,
            )


def _digest(data: bytes) -> str:
    return hashlib.blake2b(data, digest_size=16).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ensure_root(conn: sqlite3.Connection, root: Root) -> int:
    conn.execute(
        "INSERT INTO roots(name, path, include, exclude, watch) VALUES(?, ?, ?, ?, ?) "
        "ON CONFLICT(name) DO UPDATE SET path=excluded.path, include=excluded.include, "
        "exclude=excluded.exclude, watch=excluded.watch",
        (
            root.name,
            str(root.path),
            json.dumps(list(root.include)),
            json.dumps(list(root.exclude)),
            int(root.watch),
        ),
    )
    row = conn.execute("SELECT id FROM roots WHERE name = ?", (root.name,)).fetchone()
    assert row is not None
    return int(row[0])


def _drop_chunks(conn: sqlite3.Connection, doc_id: int) -> None:
    ids = [row[0] for row in conn.execute("SELECT id FROM chunks WHERE doc_id = ?", (doc_id,))]
    if ids:
        conn.executemany("DELETE FROM chunks_fts WHERE rowid = ?", [(chunk_id,) for chunk_id in ids])
        conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))


def _drop_contents_if_unused(
    conn: sqlite3.Connection, bytes_hash: str, doc_id: int
) -> None:
    """Delete the stored text once no live document references it.

    ``contents`` is keyed by bytes hash, and two documents with the same bytes
    share one row, so sealing one must not remove text the other still needs.
    Without this, a sealed document would keep its plaintext in the catalog.
    """
    used = conn.execute(
        "SELECT COUNT(*) FROM docs WHERE bytes_hash = ? AND state != 'deleted' AND id != ?",
        (bytes_hash, doc_id),
    ).fetchone()[0]
    if used == 0:
        conn.execute("DELETE FROM contents WHERE bytes_hash = ?", (bytes_hash,))


def _seal_document(
    conn: sqlite3.Connection, doc_id: int, reason: str, entry: FileEntry | None = None
) -> None:
    """Seal a document and drop everything that could leak its text.

    Sealing is not a flag on a row that keeps its chunks: the point is that the
    text no longer exists in the catalog, so search, ``get_document`` and a
    later backup of the database all see nothing.

    ``entry`` records the stat that caused the decision, so the next sweep
    recognises the file as unchanged instead of re-sealing it on every pass.
    """
    row = conn.execute("SELECT bytes_hash FROM docs WHERE id = ?", (doc_id,)).fetchone()
    _drop_chunks(conn, doc_id)
    if row is not None and row["bytes_hash"]:
        _drop_contents_if_unused(conn, row["bytes_hash"], doc_id)
    if entry is None:
        conn.execute(
            "UPDATE docs SET state='sealed', attempts=0, last_error=? WHERE id=?",
            (reason, doc_id),
        )
        return
    conn.execute(
        "UPDATE docs SET state='sealed', attempts=0, last_error=?, size=?, mtime_ns=?, "
        "ino=?, dev=? WHERE id=?",
        (reason, entry.size, entry.mtime_ns, entry.ino, entry.dev, doc_id),
    )


def _load_text(conn: sqlite3.Connection, data: bytes) -> tuple[str, str, str]:
    """Return ``(bytes_hash, text, encoding)`` without storing anything yet.

    Decoding happens before the credential check on purpose: the policy must
    see the text before it can decide, and nothing may be written until the
    decision is made.
    """
    bytes_hash = _digest(data)
    row = conn.execute(
        "SELECT text, encoding FROM contents WHERE bytes_hash = ?", (bytes_hash,)
    ).fetchone()
    if row is not None:
        return bytes_hash, row["text"], row["encoding"]
    text, encoding = decode_bytes(data)
    return bytes_hash, text, encoding


def _index_document(
    conn: sqlite3.Connection, config: Config, doc_id: int, data: bytes, entry: FileEntry
) -> int:
    if config.sensitive_enabled:
        reason = sensitive.path_reason(entry.rel_path, config.sensitive_allow)
        if reason:
            _seal_document(conn, doc_id, f"sensitive path ({reason})", entry)
            return 0
    bytes_hash, text, encoding = _load_text(conn, data)
    if config.sensitive_enabled and not sensitive.is_allowed(
        entry.rel_path, config.sensitive_allow
    ):
        hit = sensitive.text_reason(text)
        if hit:
            _seal_document(conn, doc_id, f"sensitive content ({hit[0]})", entry)
            return 0
    # Only now, after the policy has seen the text, may it be stored.
    conn.execute(
        "INSERT OR IGNORE INTO contents(bytes_hash, text, encoding) VALUES(?, ?, ?)",
        (bytes_hash, text, encoding),
    )
    text_hash = _digest(text.encode("utf-8"))
    row = conn.execute(
        "SELECT bytes_hash, text_hash, state FROM docs WHERE id = ?", (doc_id,)
    ).fetchone()
    assert row is not None
    # The text is unchanged (a line-ending or encoding rewrite): the chunks are
    # still valid, so only the bookkeeping moves.
    if row["state"] == "indexed" and row["text_hash"] == text_hash:
        conn.execute(
            "UPDATE docs SET size=?, mtime_ns=?, ino=?, dev=?, bytes_hash=? WHERE id=?",
            (entry.size, entry.mtime_ns, entry.ino, entry.dev, bytes_hash, doc_id),
        )
        return 0

    chunks, truncated = chunk_markdown(
        text,
        max_tokens=config.chunk_tokens,
        overlap=config.overlap_tokens,
        max_chunks=config.max_chunks,
    )
    _drop_chunks(conn, doc_id)
    for sequence, chunk in enumerate(chunks):
        cursor = conn.execute(
            "INSERT INTO chunks(doc_id, seq, heading, start_line, end_line, text, tokens) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            (
                doc_id,
                sequence,
                chunk.heading or None,
                chunk.start_line,
                chunk.end_line,
                chunk.text,
                chunk.tokens,
            ),
        )
        # The heading is part of what a reader sees, so it is searchable; it is
        # stored separately from the body and never duplicated into chunk.text.
        searchable = f"{chunk.heading}\n{chunk.text}" if chunk.heading else chunk.text
        conn.execute(
            "INSERT INTO chunks_fts(rowid, terms) VALUES(?, ?)",
            (cursor.lastrowid, " ".join(tokenize(searchable))),
        )
    note = "chunk cap reached; tail not indexed" if truncated else None
    conn.execute(
        "UPDATE docs SET size=?, mtime_ns=?, ino=?, dev=?, bytes_hash=?, text_hash=?, "
        "state=?, attempts=0, last_error=?, indexed_at=? WHERE id=?",
        (
            entry.size,
            entry.mtime_ns,
            entry.ino,
            entry.dev,
            bytes_hash,
            text_hash,
            "sealed" if truncated else "indexed",
            note,
            _now(),
            doc_id,
        ),
    )
    return len(chunks)


def _insert_doc(conn: sqlite3.Connection, root_id: int, entry: FileEntry) -> int:
    conn.execute(
        "INSERT INTO docs(root_id, rel_path, ext, size, mtime_ns, ino, dev, state) "
        "VALUES(?, ?, ?, ?, ?, ?, ?, 'new')",
        (
            root_id,
            entry.rel_path,
            Path(entry.rel_path).suffix.lower().lstrip("."),
            entry.size,
            entry.mtime_ns,
            entry.ino,
            entry.dev,
        ),
    )
    return int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])


def _resurrect_doc(conn: sqlite3.Connection, doc_id: int) -> None:
    """Return a tombstoned row to service, forcing a fresh chunk pass.

    A deleted document keeps its row but loses its chunks, and
    ``(root_id, rel_path)`` is unique, so a file reappearing at a deleted path
    must reuse that row: inserting a second one hits the constraint. The state
    is reset to 'new' so ``_index_document`` cannot take its text-hash shortcut
    and leave an "indexed" document with no chunks.
    """
    conn.execute(
        "UPDATE docs SET state='new', attempts=0, last_error=NULL, deleted_at=NULL WHERE id=?",
        (doc_id,),
    )


# Bump when the credential policy changes shape: the stored version decides
# whether an existing catalog is re-checked against the new rules.
SENSITIVE_POLICY_VERSION = "1"


def rescan_sensitive(conn: sqlite3.Connection, config: Config) -> dict[str, int]:
    """Apply the credential policy to documents indexed before it existed.

    The sweep's unchanged shortcut trusts ``(size, mtime, inode)``, so a file
    that was indexed before the policy shipped would never be looked at again.
    This walks the catalog once per policy version instead of re-reading every
    file: names come from ``docs``, text from ``contents``.
    """
    sealed_paths = 0
    sealed_content = 0
    if not config.sensitive_enabled:
        return {"sealed_paths": 0, "sealed_content": 0}
    for row in conn.execute("SELECT id, rel_path FROM docs WHERE state = 'indexed'"):
        reason = sensitive.path_reason(row["rel_path"], config.sensitive_allow)
        if reason:
            _seal_document(conn, int(row["id"]), f"sensitive path ({reason})")
            sealed_paths += 1
    by_hash = sensitive.secret_document_hashes(conn)
    for bytes_hash, label in by_hash.items():
        for row in conn.execute(
            "SELECT id FROM docs WHERE bytes_hash = ? AND state = 'indexed'", (bytes_hash,)
        ):
            _seal_document(conn, int(row["id"]), f"sensitive content ({label})")
            sealed_content += 1
    conn.commit()
    return {"sealed_paths": sealed_paths, "sealed_content": sealed_content}


def scan(
    conn: sqlite3.Connection,
    config: Config,
    *,
    dry_run: bool = False,
    progress: Callable[[str], None] | None = None,
) -> Stats:
    """Bring the catalog in line with the roots, processing changed documents."""
    stats = Stats()
    commit_every = 200

    if not dry_run:
        version = SENSITIVE_POLICY_VERSION if config.sensitive_enabled else "off"
        if get_meta(conn, "sensitive_policy_version") != version:
            rescan_sensitive(conn, config)
            set_meta(conn, "sensitive_policy_version", version)
            conn.commit()

    for root in config.roots:
        if not root.path.is_dir():
            stats.errors.append(f"root {root.name}: not a directory: {root.path}")
            continue
        stats.roots += 1
        root_id = 0 if dry_run else _ensure_root(conn, root)

        # Tombstones stay in this map on purpose. `(root_id, rel_path)` is
        # unique, so a deleted document still owns its key: a file reappearing
        # at that path must reuse the row instead of inserting a second one.
        existing = {}
        if not dry_run:
            existing = {
                row["rel_path"]: row
                for row in conn.execute(
                    "SELECT id, rel_path, size, mtime_ns, ino, dev, bytes_hash, text_hash, state "
                    "FROM docs WHERE root_id = ?",
                    (root_id,),
                )
            }
        # A tombstone's inode belongs to a file that no longer exists, and the
        # kernel hands that inode out again, so only a live row can witness a
        # rename.
        inode_map = {
            (row["dev"], row["ino"]): row
            for row in existing.values()
            if row["ino"] and row["dev"] and row["state"] != "deleted"
        }

        entries = list(iter_files(root, config.prose_ext))
        stats.seen += len(entries)
        seen: set[str] = set()
        pending: list[tuple[FileEntry, sqlite3.Row | None]] = []
        processed = 0

        for entry in entries:
            seen.add(entry.rel_path)
            row = existing.get(entry.rel_path)
            if row is None or row["state"] == "deleted":
                # A rename only ever moves a live row into a path that holds no
                # row at all, tombstone included: the target key is then
                # provably free, so the UPDATE cannot collide.
                if row is None:
                    renamed = inode_map.get((entry.dev, entry.ino))
                    if renamed is not None and renamed["rel_path"] not in seen:
                        if not dry_run:
                            del existing[renamed["rel_path"]]
                            conn.execute(
                                "UPDATE docs SET rel_path=?, size=?, mtime_ns=? WHERE id=?",
                                (entry.rel_path, entry.size, entry.mtime_ns, renamed["id"]),
                            )
                        stats.renamed += 1
                        continue
                pending.append((entry, row))
                continue
            if (
                row["size"] == entry.size
                and row["mtime_ns"] == entry.mtime_ns
                and row["ino"] == entry.ino
                and row["state"] in ("indexed", "sealed")
            ):
                stats.unchanged += 1
                continue
            pending.append((entry, row))

        for entry, row in pending:
            if dry_run:
                if entry.size > config.max_file_bytes:
                    stats.sealed += 1
                else:
                    stats.added += 1
                continue
            if row is None:
                doc_id = _insert_doc(conn, root_id, entry)
                stats.added += 1
            elif row["state"] == "deleted":
                doc_id = int(row["id"])
                _resurrect_doc(conn, doc_id)
                stats.added += 1
            else:
                doc_id = int(row["id"])
                stats.changed += 1

            if config.sensitive_enabled:
                reason = sensitive.path_reason(entry.rel_path, config.sensitive_allow)
                if reason:
                    _seal_document(conn, doc_id, f"sensitive path ({reason})", entry)
                    stats.sealed += 1
                    continue
            if entry.size > config.max_file_bytes:
                conn.execute(
                    "UPDATE docs SET state='sealed', last_error=? WHERE id=?",
                    (f"larger than {config.max_file_bytes // (1024 * 1024)} MB", doc_id),
                )
                stats.sealed += 1
                continue
            try:
                data = entry.path.read_bytes()
                stats.bytes_read += len(data)
                stats.chunks += _index_document(conn, config, doc_id, data, entry)
            except (BinaryFile, DecodeError) as exc:
                conn.execute(
                    "UPDATE docs SET state='sealed', attempts=attempts+1, last_error=? WHERE id=?",
                    (str(exc), doc_id),
                )
                stats.sealed += 1
            except OSError as exc:
                conn.execute(
                    "UPDATE docs SET state='failed', attempts=attempts+1, last_error=? WHERE id=?",
                    (str(exc), doc_id),
                )
                stats.failed += 1
                stats.errors.append(f"{entry.rel_path}: {exc}")
            processed += 1
            if progress and processed % 500 == 0:
                progress(f"{root.name}: {processed}/{len(pending)}")
            if processed % commit_every == 0:
                conn.commit()

        for relative, row in existing.items():
            if relative in seen or row["state"] == "deleted":
                continue
            if dry_run:
                stats.deleted += 1
                continue
            _drop_chunks(conn, int(row["id"]))
            if row["bytes_hash"]:
                _drop_contents_if_unused(conn, row["bytes_hash"], int(row["id"]))
            conn.execute(
                "UPDATE docs SET state='deleted', deleted_at=? WHERE id=?",
                (_now(), row["id"]),
            )
            stats.deleted += 1

        conn.commit()

    if not dry_run:
        # Sealing, deletion and the new name policy all drop a document's text,
        # but an older catalog can still hold rows nothing references — text
        # that is invisible to the API yet present in the file and every backup
        # of it. One sweep is the cheapest place to collect that garbage.
        conn.execute(
            "DELETE FROM contents WHERE NOT EXISTS ("
            "SELECT 1 FROM docs d WHERE d.bytes_hash = contents.bytes_hash "
            "AND d.state != 'deleted')"
        )
        set_meta(conn, "last_sweep_at", _now())
        conn.commit()
    return stats


def root_for_path(config: Config, path: Path) -> tuple[Root, str] | None:
    """The configured root that owns ``path``, with the root-relative path.

    The deepest matching root wins, so a root nested inside another one is not
    shadowed by its parent.
    """
    resolved = path.resolve(strict=False)
    best: tuple[int, Root, str] | None = None
    for root in config.roots:
        base = root.path.resolve(strict=False)
        try:
            relative = resolved.relative_to(base)
        except ValueError:
            continue
        depth = len(base.parts)
        if best is None or depth > best[0]:
            best = (depth, root, relative.as_posix())
    if best is None:
        return None
    return best[1], best[2]


def reindex_path(conn: sqlite3.Connection, config: Config, path: str) -> dict[str, object]:
    """Index one file now instead of waiting for the next sweep.

    The timer sweep stays the correctness mechanism: it finds files nobody told
    the daemon about. A writer that already knows which file it changed — the
    assistant appending a memory note — calls this so the new text is searchable
    in the same turn. The path must be absolute and inside a configured root;
    excluded or oversized files are refused rather than silently skipped.
    """
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        raise ValueError("path must be absolute")
    resolved = candidate.resolve(strict=False)
    located = root_for_path(config, resolved)
    if located is None:
        raise LookupError(f"not under any configured root: {resolved}")
    root, rel_path = located
    if not resolved.is_file():
        raise LookupError(f"not a file: {resolved}")
    if not _wanted(rel_path, resolved.name, root, config.prose_ext):
        raise LookupError(f"not an indexed file type: {rel_path}")
    if config.sensitive_enabled:
        reason = sensitive.path_reason(rel_path, config.sensitive_allow)
        if reason:
            raise LookupError(f"sensitive path, not indexed: {rel_path} ({reason})")
    stat = resolved.stat()
    if stat.st_size > config.max_file_bytes:
        raise LookupError(f"larger than the index limit: {rel_path}")
    entry = FileEntry(
        rel_path=rel_path,
        path=resolved,
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        ino=stat.st_ino,
        dev=stat.st_dev,
    )
    root_id = _ensure_root(conn, root)
    row = conn.execute(
        "SELECT id, state FROM docs WHERE root_id = ? AND rel_path = ?",
        (root_id, rel_path),
    ).fetchone()
    created = row is None
    if row is None:
        doc_id = _insert_doc(conn, root_id, entry)
    else:
        doc_id = int(row["id"])
        if row["state"] == "deleted":
            _resurrect_doc(conn, doc_id)
    try:
        chunks = _index_document(conn, config, doc_id, resolved.read_bytes(), entry)
    except (BinaryFile, DecodeError) as exc:
        conn.execute(
            "UPDATE docs SET state='sealed', attempts=attempts+1, last_error=? WHERE id=?",
            (str(exc), doc_id),
        )
        conn.commit()
        raise LookupError(f"cannot index {rel_path}: {exc}") from exc
    state = conn.execute("SELECT state FROM docs WHERE id = ?", (doc_id,)).fetchone()[0]
    if state != "indexed":
        conn.commit()
        raise LookupError(f"not indexed: {rel_path} ({state})")
    conn.commit()
    return {
        "root": root.name,
        "path": rel_path,
        "chunks": chunks,
        "created": created,
    }

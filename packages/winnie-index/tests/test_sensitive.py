from __future__ import annotations

import json
import os
import stat
from dataclasses import replace
from pathlib import Path

import pytest
from winnie_index import db
from winnie_index.cli import main
from winnie_index.config import Config
from winnie_index.scan import scan
from winnie_index.search import get_document, search


def _write_token(tree: Path) -> Path:
    target = tree / "roots" / "notes" / ".gh_token.txt"
    target.write_text("ghp_" + "A" * 36 + "\n", encoding="utf-8")
    return target


def _row(conn, rel_path: str):
    return conn.execute(
        "SELECT id, state, last_error, bytes_hash FROM docs WHERE rel_path = ?", (rel_path,)
    ).fetchone()


def _stored_text_count(conn, needle: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM contents WHERE text LIKE ?", (f"%{needle}%",)
    ).fetchone()[0]


def test_credential_filename_is_sealed_before_reading(conn, config: Config, tree: Path):
    _write_token(tree)
    scan(conn, config)
    row = _row(conn, ".gh_token.txt")
    assert row["state"] == "sealed"
    assert "sensitive path" in row["last_error"]
    assert _stored_text_count(conn, "ghp_") == 0
    assert search(conn, config, "ghp_") == []
    with pytest.raises(LookupError):
        get_document(conn, config, ".gh_token.txt")


def test_credential_text_is_sealed_without_storing_it(conn, config: Config, tree: Path):
    target = tree / "roots" / "notes" / "notes.md"
    target.write_text("# 记录\n\nxyzzy 临时 key: sk-" + "b" * 40 + "\n", encoding="utf-8")
    scan(conn, config)
    row = _row(conn, "notes.md")
    assert row["state"] == "sealed"
    assert "sensitive content (api key)" in row["last_error"]
    assert _stored_text_count(conn, "sk-") == 0
    assert search(conn, config, "xyzzy") == []


def test_allow_list_admits_a_quoted_secret(conn, config: Config, tree: Path):
    target = tree / "roots" / "notes" / "key-notes.md"
    target.write_text("# 记录\n\nghp_" + "C" * 36 + "\n", encoding="utf-8")
    allowed = replace(config, sensitive_allow=("key-notes.md",))
    scan(conn, allowed)
    assert _row(conn, "key-notes.md")["state"] == "indexed"
    assert "ghp_" in str(get_document(conn, allowed, "key-notes.md")["text"])


def test_policy_seals_documents_indexed_before_it_existed(conn, config: Config, tree: Path):
    _write_token(tree)
    off = replace(config, sensitive_enabled=False)
    scan(conn, off)
    assert _row(conn, ".gh_token.txt")["state"] == "indexed"
    assert _stored_text_count(conn, "ghp_") == 1

    scan(conn, config)
    assert _row(conn, ".gh_token.txt")["state"] == "sealed"
    assert _stored_text_count(conn, "ghp_") == 0
    assert search(conn, config, "ghp_") == []


def test_get_document_seals_a_secret_the_scan_missed(conn, config: Config, tree: Path):
    target = tree / "roots" / "notes" / "leak.md"
    target.write_text("token: ghp_" + "D" * 36 + "\n", encoding="utf-8")
    off = replace(config, sensitive_enabled=False)
    scan(conn, off)
    assert _row(conn, "leak.md")["state"] == "indexed"

    with pytest.raises(LookupError):
        get_document(conn, config, "leak.md")
    assert _row(conn, "leak.md")["state"] == "sealed"
    assert _stored_text_count(conn, "ghp_") == 0


def test_purge_removes_rows_chunks_and_text(
    conn, config: Config, tree: Path, config_path: Path, capsys
):
    sync = tree / "roots" / "notes" / "Sync"
    sync.mkdir()
    (sync / "old.md").write_text("这段历史内容要被清掉\n", encoding="utf-8")
    (tree / "roots" / "notes" / "keep.md").write_text("这段保留\n", encoding="utf-8")
    scan(conn, config)

    assert main(["--config", str(config_path), "purge", "--match", "Sync/*"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["purged"] == 1
    assert _row(conn, "Sync/old.md") is None
    assert _row(conn, "keep.md")["state"] == "indexed"
    assert _stored_text_count(conn, "历史内容") == 0
    assert search(conn, config, "这段保留")


def test_removing_a_file_drops_its_stored_text(conn, config: Config, tree: Path):
    target = tree / "roots" / "notes" / "gone.md"
    target.write_text("唯检索词 zzzgone\n", encoding="utf-8")
    scan(conn, config)
    target.unlink()
    scan(conn, config)
    assert _row(conn, "gone.md")["state"] == "deleted"
    assert _stored_text_count(conn, "zzzgone") == 0


def test_catalog_and_data_dir_are_private(conn, config: Config):
    assert stat.S_IMODE(os.stat(config.db_path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(config.data_dir).st_mode) == 0o700
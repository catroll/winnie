"""Credential policy: decide, without a model, whether a path or text is secret.

The index stores document text verbatim so ``get_document`` can return it later.
That is only safe while the corpus contains no credentials, which stopped being
true once a whole home directory was synced into a root. This module is the
fail-closed gate: a document whose *path* looks like a credential store, or
whose *text* contains something shaped like a live key, is sealed before its
text is written to the catalog — it is then neither searchable nor readable.

The policy is deliberately conservative and mechanical. False positives (a chat
transcript that quotes a key) are sealed too; the explicit ``sensitive.allow``
globs in the configuration are the escape hatch, and ``doctor`` lists what the
policy is holding back.
"""

from __future__ import annotations

import fnmatch
import re
import sqlite3
from pathlib import PurePosixPath

# Basenames that are credential stores by definition. Case-insensitive.
SECRET_BASENAME_GLOBS: tuple[str, ...] = (
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.kdbx",
    "*.ppk",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    ".env",
    ".env.*",
    ".netrc",
    "_netrc",
    ".pgpass",
    ".my.cnf",
    ".dbshell",
    ".git-credentials",
    ".npmrc",
    ".pypirc",
    ".htpasswd",
    ".bash_history",
    ".zsh_history",
    ".python_history",
    ".history",
    ".Xauthority",
    ".ICEauthority",
    ".erlang.cookie",
)

# Paths whose contents are credentials even when the basename looks ordinary.
SECRET_DIR_GLOBS: tuple[str, ...] = (
    "*/.ssh/*",
    "*/.gnupg/*",
    "*/.aws/*",
    "*/.kube/config",
    "*/.docker/config.json",
    "*/.config/gh/*",
    "*/.config/gcloud/*",
    "*/.password-store/*",
)

# A dotfile that names its own purpose is enough; notes rarely start with a dot.
SECRET_DOTFILE_WORDS: tuple[str, ...] = (
    "token",
    "secret",
    "credential",
    "passwd",
    "password",
    "apikey",
    "api_key",
    "auth",
)

# Live-key shapes. Matching any one seals the whole document.
TEXT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github classic token", re.compile(r"ghp_[A-Za-z0-9]{30,}")),
    ("github fine-grained token", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("api key", re.compile(r"\bsk-[A-Za-z0-9_-]{32,}\b")),
    ("aws access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("google api key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("gitlab token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}")),
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)

def is_allowed(rel_path: str, allow: tuple[str, ...]) -> bool:
    """True when the owner listed this path as an explicit exception."""
    if not allow:
        return False
    name = PurePosixPath(rel_path).name
    return any(
        fnmatch.fnmatch(rel_path, pattern) or fnmatch.fnmatch(name, pattern)
        for pattern in allow
    )


def name_reason(rel_path: str) -> str | None:
    """Why the path itself is a credential, or None for ordinary notes."""
    path = PurePosixPath(rel_path)
    name = path.name.lower()
    for pattern in SECRET_BASENAME_GLOBS:
        if fnmatch.fnmatch(name, pattern):
            return f"credential filename ({pattern})"
    lowered = rel_path.lower()
    for pattern in SECRET_DIR_GLOBS:
        if fnmatch.fnmatch(lowered, pattern):
            return f"credential directory ({pattern})"
    if name.startswith("."):
        for word in SECRET_DOTFILE_WORDS:
            if word in name:
                return f"dotfile name contains {word!r}"
    return None


def text_reason(text: str) -> tuple[str, str] | None:
    """(pattern name, matched prefix) for a credential-shaped string, or None.

    The matched prefix is only the first few characters: the whole match never
    leaves this function, so it cannot end up in a log or a test failure.
    """
    for label, pattern in TEXT_PATTERNS:
        match = pattern.search(text)
        if match:
            return label, match.group(0)[:4]
    return None


def path_reason(rel_path: str, allow: tuple[str, ...]) -> str | None:
    """The reason to seal a document by path, or None when it is allowed."""
    if is_allowed(rel_path, allow):
        return None
    return name_reason(rel_path)


def secret_document_hashes(conn: sqlite3.Connection) -> dict[str, str]:
    """Map bytes_hash -> pattern label for every stored text that looks secret."""
    found: dict[str, str] = {}
    for label, pattern in TEXT_PATTERNS:
        hint = _HINTS[label]
        for row in conn.execute(
            "SELECT bytes_hash, text FROM contents WHERE text LIKE ?", (f"%{hint}%",)
        ):
            if pattern.search(row["text"]) is not None:
                found[row["bytes_hash"]] = label
    return found


# The literal that must be present for a pattern to match; it lets SQL narrow
# the scan to candidate rows before the regex sees them.
_HINTS: dict[str, str] = {
    "github classic token": "ghp_",
    "github fine-grained token": "github_pat_",
    "api key": "sk-",
    "aws access key": "AKIA",
    "slack token": "xox",
    "google api key": "AIza",
    "gitlab token": "glpat-",
    "private key block": "-----BEGIN",
}
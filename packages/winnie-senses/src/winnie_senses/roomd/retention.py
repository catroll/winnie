"""Keep the last N days of segments, delete the rest.

Retention follows the date in the directory name, not the file mtime: a file
copied or touched by a backup must not extend its own life.
"""

from __future__ import annotations

import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

from . import clips
from .segment import prune_index


def prune(root: Path, days: int, now: datetime | None = None) -> dict:
    """Delete segment days older than `days` calendar days, today included.

    Returns a summary for `/state`.  ``days <= 0`` disables retention.
    """
    if days <= 0:
        return {
            "enabled": False,
            "removed_days": [],
            "removed_audio_days": [],
            "removed_bytes": 0,
            "pruned_index": 0,
            "pruned_clips": 0,
        }
    today = (now or datetime.now()).date()
    cutoff = today - timedelta(days=days - 1)
    removed: list[str] = []
    freed = 0

    segments = root / "segments"
    if segments.is_dir():
        for day in sorted(segments.iterdir()):
            if not day.is_dir():
                continue
            try:
                parsed = date.fromisoformat(day.name)
            except ValueError:
                continue
            if parsed >= cutoff:
                continue
            freed += _size(day)
            shutil.rmtree(day)
            removed.append(day.name)

    freed += _prune_failed(root / "failed", cutoff)
    removed_audio = _prune_days(root / "audio", cutoff)
    freed += removed_audio[1]
    removed_audio_days = removed_audio[0]
    pruned = prune_index(root)
    # MP4s are a disposable cache; they are kept for a week, not for the whole
    # retention window, because a clip can be rebuilt from its Matroska source.
    pruned_clips = clips.prune(root, days=min(days, clips.CACHE_DAYS), now=now)
    return {
        "enabled": True,
        "cutoff": cutoff.isoformat(),
        "removed_days": removed,
        "removed_audio_days": removed_audio_days,
        "removed_bytes": freed,
        "pruned_index": pruned,
        "pruned_clips": pruned_clips,
    }


def _prune_failed(failed: Path, cutoff: date) -> int:
    """Frames parked by a failed mux follow the same age rule."""
    if not failed.is_dir():
        return 0
    freed = 0
    for item in failed.iterdir():
        try:
            if datetime.fromtimestamp(item.stat().st_mtime).date() >= cutoff:
                continue
            if item.is_file():
                freed += item.stat().st_size
                item.unlink()
        except OSError:
            continue
    return freed


def _prune_days(folder: Path, cutoff: date) -> tuple[list[str], int]:
    """Delete `YYYY-MM-DD` day directories older than the cutoff."""
    removed: list[str] = []
    freed = 0
    if not folder.is_dir():
        return removed, freed
    for day in sorted(folder.iterdir()):
        if not day.is_dir():
            continue
        try:
            parsed = date.fromisoformat(day.name)
        except ValueError:
            continue
        if parsed >= cutoff:
            continue
        freed += _size(day)
        shutil.rmtree(day)
        removed.append(day.name)
    return removed, freed


def _size(path: Path) -> int:
    try:
        return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    except OSError:
        return 0

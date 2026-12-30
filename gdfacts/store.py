"""Safe JSON files: corrupted or missing files fall back to a default, writes are atomic."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ROOT = Path(os.getenv("GDFACTS_DIR", "data/gdfacts"))


def path(*parts: str) -> Path:
    return ROOT.joinpath(*parts)


def load(file: Path, default: Any) -> Any:
    """The file's JSON, or ``default`` when it's missing, unreadable or the wrong type.
    A corrupted file is kept as ``<name>.corrupt`` so nothing is silently lost."""
    if not file.exists():
        return default
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("Corrupted JSON in %s (%s); starting from a default", file, exc)
        try:
            os.replace(file, file.with_suffix(file.suffix + ".corrupt"))
        except OSError:
            pass
        return default
    if not isinstance(data, type(default)):
        log.warning("Unexpected JSON type in %s; starting from a default", file)
        return default
    return data


def save(file: Path, data: Any) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(file.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, file)

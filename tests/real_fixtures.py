"""Load saved real responses from ``tests/fixtures/real/``.

Usage::

    from tests.real_fixtures import load_fixture

    feed = load_fixture("greenhouse", "jobs_figma")   # parsed JSON
    rules = load_fixture("lever", "robots_api")       # text

See ``tests/fixtures/real/README.md`` for how fixtures are captured.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "real"
MANIFEST_PATH = FIXTURE_ROOT / "manifest.json"

CAPTURED = "captured"


def load_manifest() -> list[dict[str, Any]]:
    """Return every manifest entry, captured or not."""
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))["fixtures"]


def manifest_entry(platform: str, name: str) -> dict[str, Any]:
    """Return the manifest entry for ``platform`` and ``name``."""
    for entry in load_manifest():
        if entry["platform"] == platform and entry["name"] == name:
            return entry
    raise LookupError(f"no fixture {platform}/{name} in {MANIFEST_PATH.name}")


def fixture_path(platform: str, name: str) -> Path:
    """Return the file holding a captured fixture."""
    entry = manifest_entry(platform, name)
    if entry["status"] != CAPTURED:
        raise LookupError(f"fixture {platform}/{name} has no file: {entry['status']}")
    return FIXTURE_ROOT / entry["file"]


def load_fixture(platform: str, name: str) -> Any:
    """Load a fixture: parsed data for ``.json`` files, text for anything else."""
    path = fixture_path(platform, name)
    text = path.read_text(encoding="utf-8")
    return json.loads(text) if path.suffix == ".json" else text

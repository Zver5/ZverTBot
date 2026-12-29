#!/usr/bin/env python3
"""Reject mutable GitHub Action references in workflow files."""

from __future__ import annotations

import re
import sys
from pathlib import Path

WORKFLOW_DIR = Path(__file__).resolve().parents[1] / ".github" / "workflows"
USE_PATTERN = re.compile(r"^\s*uses:\s*([^\s#]+)")
SHA_PATTERN = re.compile(r"^[^@]+@[0-9a-f]{40}$")


def find_unpinned_actions(workflow_text: str) -> list[str]:
    """Return external action references that are not pinned to a full SHA."""
    unpinned = []
    for line_number, line in enumerate(workflow_text.splitlines(), start=1):
        match = USE_PATTERN.match(line)
        if not match:
            continue
        reference = match.group(1)
        if reference.startswith("./"):
            continue
        if not SHA_PATTERN.fullmatch(reference):
            unpinned.append(f"line {line_number}: {reference}")
    return unpinned


def main() -> int:
    failures = []
    for workflow in sorted(WORKFLOW_DIR.glob("*.yml")):
        for finding in find_unpinned_actions(workflow.read_text(encoding="utf-8")):
            relative_path = workflow.relative_to(WORKFLOW_DIR.parent.parent)
            failures.append(f"{relative_path}: {finding}")

    if failures:
        print("Unpinned GitHub Actions found:", file=sys.stderr)
        print("\n".join(failures), file=sys.stderr)
        return 1

    print("All external GitHub Actions are pinned to full commit SHAs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

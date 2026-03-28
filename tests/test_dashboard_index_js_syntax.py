"""
Validate inline JavaScript in dashboard/static/index.html.

Uses Node's syntax checker (`node --check`) when Node is available — catches
stray braces / parse errors that leave the UI stuck on \"Loading…\".
Skipped locally if `node` is not installed; CI must install Node (see .github/workflows).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

INDEX_HTML = Path(__file__).resolve().parent.parent / "dashboard" / "static" / "index.html"


def _inline_script_bodies(html: str) -> list[str]:
    """Return contents of <script> tags that do not load external src."""
    bodies: list[str] = []
    for m in re.finditer(r"<script([^>]*)>(.*?)</script>", html, re.DOTALL | re.IGNORECASE):
        attrs = m.group(1)
        if re.search(r"\bsrc\s*=", attrs, re.IGNORECASE):
            continue
        body = m.group(2).strip()
        if body:
            bodies.append(body)
    return bodies


def test_dashboard_index_has_inline_scripts() -> None:
    text = INDEX_HTML.read_text(encoding="utf-8")
    bodies = _inline_script_bodies(text)
    assert len(bodies) >= 1, "Expected at least one inline <script> block in index.html"


def test_dashboard_inline_scripts_parse_with_node() -> None:
    if shutil.which("node") is None:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail(
                "Node.js is required in CI to syntax-check dashboard/static/index.html. "
                "Ensure actions/setup-node runs before pytest."
            )
        pytest.skip("node not installed — install Node.js to enforce dashboard JS syntax checks")

    text = INDEX_HTML.read_text(encoding="utf-8")
    bodies = _inline_script_bodies(text)
    assert bodies, "no inline script bodies"

    for i, body in enumerate(bodies):
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=f"_dashboard_inline_{i}.js",
            delete=False,
            encoding="utf-8",
        ) as tmp:
            tmp.write(body)
            tmp_path = tmp.name
        try:
            proc = subprocess.run(
                ["node", "--check", tmp_path],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        finally:
            Path(tmp_path).unlink(missing_ok=True)

        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            pytest.fail(
                f"Dashboard inline script block #{i} failed `node --check`.\n"
                f"{err}\n"
                f"(File: {INDEX_HTML})"
            )

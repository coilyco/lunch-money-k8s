"""publish-image.sh builds only an absent tag, against a stub docker and no registry."""

import os
import stat
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "publish-image.sh"
SHA = "b" * 40

STUB = """#!/usr/bin/env bash
echo "$1" >> "${STUB_DIR}/calls"
case "$1" in
  manifest)
    case "${MANIFEST}" in
      present) exit 0 ;;
      error) echo "Get ghcr.io: unauthorized" >&2; exit 1 ;;
      *) [ -f "${STUB_DIR}/pushed" ] && exit 0
         echo "no such manifest: ghcr.io/coilyco/lunch-money-mcp:tag" >&2; exit 1 ;;
    esac ;;
  push) touch "${STUB_DIR}/pushed" ;;
  buildx) echo "sha256:feedface" ;;
esac
"""


def run(tmp_path, manifest):
    stub = tmp_path / "docker"
    stub.write_text(STUB)
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "STUB_DIR": str(tmp_path),
        "GITHUB_TOKEN": "t",
        "GITHUB_SHA": SHA,
        "MANIFEST": manifest,
    }
    result = subprocess.run(
        ["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=False
    )
    calls = (tmp_path / "calls").read_text().split() if (tmp_path / "calls").exists() else []
    return result, calls


def test_absent_tag_is_built_and_pushed(tmp_path):
    result, calls = run(tmp_path, "absent")
    assert result.returncode == 0
    assert "build" in calls and "push" in calls


def test_existing_tag_is_not_rebuilt_or_pushed(tmp_path):
    result, calls = run(tmp_path, "present")
    assert result.returncode == 0
    assert "build" not in calls and "push" not in calls
    assert "already published at sha256:feedface" in result.stderr


def test_registry_error_builds_nothing_and_fails(tmp_path):
    result, calls = run(tmp_path, "error")
    assert result.returncode == 1
    assert "build" not in calls and "push" not in calls

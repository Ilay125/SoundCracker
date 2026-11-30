"""The .cmd launchers: clean text, Windows line endings, and paths that really exist."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CMD_FILES = sorted(p for p in ROOT.rglob("*.cmd") if ".venv" not in p.parts)


def test_the_expected_launchers_exist():
    names = {p.relative_to(ROOT).as_posix() for p in CMD_FILES}
    assert {"typeracer.cmd", "setup.cmd", "viewer.cmd", "deploy/windows/install_tasks.cmd",
            "deploy/windows/start_backend.cmd", "deploy/windows/start_caddy.cmd",
            "deploy/windows/restart_backend.cmd"} <= names


@pytest.mark.parametrize("path", CMD_FILES, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_cmd_file_is_clean(path):
    data = path.read_bytes()
    # A stray control character is how "tools\viewer" once became "tools<vertical tab>iewer".
    odd = sorted({b for b in data if b < 32 and b not in (9, 10, 13)})
    assert odd == [], f"control characters {odd} in {path.name}"
    assert data.count(b"\n") == data.count(b"\r\n") > 0, "batch files need CRLF line endings"
    assert data.isascii()
    text = data.decode("ascii")
    assert "powershell" not in text.lower()


@pytest.mark.parametrize("path", CMD_FILES, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_paths_inside_the_cmd_file_exist(path):
    """Every %~dp0-relative path a launcher names must be a real file or folder."""
    text = path.read_text(encoding="ascii")
    generated = {"service.log", "caddy.log"}          # written at run time
    for rel in re.findall(r"%~dp0([A-Za-z0-9_.\\-]+)", text):
        if rel.rstrip("\\") in generated or rel.endswith(".log"):
            continue
        target = (path.parent / rel.replace("\\", "/")).resolve()
        assert target.exists(), f"{path.name} refers to {rel}, which does not exist"


@pytest.mark.skipif(sys.platform != "win32", reason="runs the launcher with cmd.exe")
def test_viewer_launcher_finds_its_page(tmp_path):
    """Run the launcher's own path logic in cmd, without opening a browser."""
    probe = tmp_path / "probe.cmd"
    lines = [ln for ln in (ROOT / "viewer.cmd").read_text(encoding="ascii").splitlines()
             if not ln.lower().startswith("start ")]
    lines = [ln.replace("%~dp0", str(ROOT) + "\\") for ln in lines]
    lines.append('if exist "%VIEWER%" (echo FOUND "%VIEWER%") else (echo MISSING)')
    probe.write_bytes("\r\n".join(lines + [""]).encode("ascii"))
    out = subprocess.run(["cmd.exe", "/c", str(probe)], capture_output=True, text=True, timeout=30)
    assert "FOUND" in out.stdout and "viewer.html" in out.stdout, out.stdout + out.stderr

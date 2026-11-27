from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]


def test_launcher_help():
    result = subprocess.run(
        [sys.executable, "-m", "mini_internet", "--help"], cwd=ROOT,
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0
    assert "--topology" in result.stdout
    assert "--network-conditions" in result.stdout
    assert "--log-dir" in result.stdout


def test_bad_configuration_fails_before_starting_devices(tmp_path):
    logs = tmp_path / "logs"
    result = subprocess.run(
        [sys.executable, "-m", "mini_internet", "--topology", str(tmp_path / "missing.toml"),
         "--log-dir", str(logs)],
        cwd=ROOT, capture_output=True, text=True, timeout=10,
    )
    assert result.returncode != 0
    assert "Cannot run mini-internet" in result.stderr
    assert "Traceback" not in result.stderr
    assert not logs.exists()

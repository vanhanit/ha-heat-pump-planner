"""Compile and run the C++ tests of the ESPHome component's rules."""

from pathlib import Path
import shutil
import subprocess

import pytest

SOURCE = Path(__file__).parent / "esphome" / "test_rules.cpp"


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_rules(tmp_path: Path) -> None:
    program = tmp_path / "rules"
    subprocess.run(
        ["g++", "-std=c++20", "-Wall", "-Wextra", "-Werror", SOURCE, "-o", program],
        check=True,
    )
    result = subprocess.run([program], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout

"""Compile and run the C++ tests of the ESPHome components."""

from pathlib import Path
import shutil
import subprocess

import pytest

SOURCES = Path(__file__).parent / "esphome"


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
@pytest.mark.parametrize("name", ["test_rules", "test_pump"])
def test_cpp(tmp_path: Path, name: str) -> None:
    source = SOURCES / f"{name}.cpp"
    program = tmp_path / "rules"
    subprocess.run(
        ["g++", "-std=c++20", "-Wall", "-Wextra", "-Werror", source, "-o", program],
        check=True,
    )
    result = subprocess.run([program], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout

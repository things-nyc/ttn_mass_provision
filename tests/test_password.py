##############################################################################
#
# Name: test_password.py
#
# Function:
#       Tests for password.py.
#
# Copyright notice and license:
#       See LICENSE.md
#
# Author:
#       Terry Moore
#
##############################################################################

import io
import pathlib

import pytest

from ttn_mass_provision.password import find_password

class Tty(io.StringIO):
    def isatty(self):
        return True

def no_prompt(_):
    raise AssertionError("prompted")

def env_file(tmp_path: pathlib.Path, text: str, mode: int = 0o600) -> pathlib.Path:
    f = tmp_path / "env"
    f.write_text(text)
    f.chmod(mode)
    return f

def test_order(tmp_path: pathlib.Path):
    f = env_file(tmp_path, "MLINUX_PASSWORD=from-file\n")
    environ = {"MLINUX_PASSWORD": "from-env"}
    assert find_password("given", f, environ, Tty(), no_prompt) == "given"
    assert find_password(None, f, environ, Tty(), no_prompt) == "from-env"
    assert find_password(None, f, {}, Tty(), no_prompt) == "from-file"
    assert find_password(None, tmp_path / "none", {}, Tty(), lambda _: "typed") == "typed"

def test_no_terminal(tmp_path: pathlib.Path):
    assert find_password(None, tmp_path / "none", {}, io.StringIO(), no_prompt) is None

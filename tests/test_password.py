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

from ttn_mass_provision.password import Error, default_env_file, find_password, read_env_file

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

def test_read_env_file(tmp_path: pathlib.Path):
    f = env_file(tmp_path, '# comment\n\nexport MLINUX_PASSWORD="a=b c"\nOTHER=x\nnot a pair\n')
    assert read_env_file(f) == {"MLINUX_PASSWORD": "a=b c", "OTHER": "x"}
    assert read_env_file(tmp_path / "missing") == {}

def test_refuses_file_others_can_read(tmp_path: pathlib.Path):
    f = env_file(tmp_path, "MLINUX_PASSWORD=x\n", 0o640)
    with pytest.raises(Error):
        read_env_file(f)

def test_order(tmp_path: pathlib.Path):
    f = env_file(tmp_path, "MLINUX_PASSWORD=from-file\n")
    environ = {"MLINUX_PASSWORD": "from-env"}
    assert find_password("given", f, environ, Tty(), no_prompt) == "given"
    assert find_password(None, f, environ, Tty(), no_prompt) == "from-env"
    assert find_password(None, f, {}, Tty(), no_prompt) == "from-file"
    assert find_password(None, tmp_path / "none", {}, Tty(), lambda _: "typed") == "typed"

def test_no_terminal(tmp_path: pathlib.Path):
    assert find_password(None, tmp_path / "none", {}, io.StringIO(), no_prompt) is None

def test_default_env_file(tmp_path: pathlib.Path):
    assert default_env_file({"XDG_CONFIG_HOME": str(tmp_path)}) == tmp_path / "ttn_mass_provision" / "env"
    assert default_env_file({}) == pathlib.Path.home() / ".config" / "ttn_mass_provision" / "env"

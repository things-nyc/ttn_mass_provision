##############################################################################
#
# Name: test_envfile.py
#
# Function:
#       Tests for envfile.py.
#
# Copyright notice and license:
#       See LICENSE.md
#
# Author:
#       Terry Moore
#
##############################################################################

import pathlib

import pytest

from ttn_mass_provision.envfile import (Error, default_env_file, find_ttn_lw_config,
                                        read_env_file, update_env_file)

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
    with pytest.raises(Error):
        update_env_file(f, {"A": "b"})

def test_default_env_file(tmp_path: pathlib.Path):
    assert default_env_file({"XDG_CONFIG_HOME": str(tmp_path)}) == tmp_path / "ttn_mass_provision" / "env"
    assert default_env_file({}) == pathlib.Path.home() / ".config" / "ttn_mass_provision" / "env"

def test_update_creates(tmp_path: pathlib.Path):
    f = tmp_path / "new" / "env"
    update_env_file(f, {"MLINUX_PASSWORD": "it's x y", "TTN_LW_CONFIG": "/a b/c.yml"})
    assert f.stat().st_mode & 0o777 == 0o600
    assert f.parent.stat().st_mode & 0o777 == 0o700
    assert read_env_file(f) == {"MLINUX_PASSWORD": "it's x y", "TTN_LW_CONFIG": "/a b/c.yml"}

def test_update_keeps_other_lines(tmp_path: pathlib.Path):
    f = env_file(tmp_path, "# mine\nexport MLINUX_PASSWORD=old\nOTHER=x\nMLINUX_PASSWORD=older\n")
    update_env_file(f, {"MLINUX_PASSWORD": "new", "TTN_LW_CONFIG": "/c.yml"})
    lines = f.read_text().splitlines()
    assert lines[0] == "# mine"
    assert lines[2] == "OTHER=x"
    assert read_env_file(f) == {"MLINUX_PASSWORD": "new", "OTHER": "x", "TTN_LW_CONFIG": "/c.yml"}
    assert not (tmp_path / "env.tmp").exists()

def test_update_refuses_unquotable(tmp_path: pathlib.Path):
    with pytest.raises(Error):
        update_env_file(tmp_path / "env", {"A": "'\""})
    with pytest.raises(Error):
        update_env_file(tmp_path / "env", {"A": "a\nb"})

def test_find_ttn_lw_config(tmp_path: pathlib.Path):
    f = env_file(tmp_path, "TTN_LW_CONFIG=/from/file.yml\n")
    assert find_ttn_lw_config(f, {"TTN_LW_CONFIG": "/from/env.yml"}) == "/from/env.yml"
    assert find_ttn_lw_config(f, {}) == "/from/file.yml"
    assert find_ttn_lw_config(tmp_path / "none", {}) is None

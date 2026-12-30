##############################################################################
#
# Name: test_conduit.py
#
# Function:
#       Tests for conduit.py, running the commands it would send to a
#       Conduit in a local shell instead.
#
# Copyright notice and license:
#       See LICENSE.md
#
# Author:
#       Terry Moore
#
##############################################################################

import argparse
import logging
import pathlib
import subprocess

import pytest

from ttn_mass_provision.conduit import Conduit

class LocalSsh:
    """Stands in for ConduitSsh: runs each sudo command in a local shell."""
    def __init__(self):
        self.commands: list[str] = []

    def sudo(self, command: str, **kwargs):
        self.commands.append(command)
        done = subprocess.run(command, shell=True, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True)
        return argparse.Namespace(ok=done.returncode == 0)

@pytest.fixture
def conduit() -> Conduit:
    c = Conduit.__new__(Conduit)
    c.mac = "00-08-00-00-00-01"
    c.logger = logging.getLogger("test_conduit")
    c.options = argparse.Namespace(debug=False, verbose=False)
    c.ssh = LocalSsh()
    return c

def test_removes_dangling_link(conduit: Conduit, tmp_path: pathlib.Path):
    link = tmp_path / "ssh_tunnel"
    link.symlink_to(tmp_path / "var-config" / "init.d" / "ssh_tunnel")
    assert conduit.remove_dangling_link(link)
    assert not link.is_symlink() and not link.exists()

def test_keeps_live_link(conduit: Conduit, tmp_path: pathlib.Path):
    target = tmp_path / "target"
    target.write_text("script\n")
    link = tmp_path / "ssh_tunnel"
    link.symlink_to(target)
    assert conduit.remove_dangling_link(link)
    assert link.is_symlink() and link.read_text() == "script\n"

def test_keeps_file(conduit: Conduit, tmp_path: pathlib.Path):
    f = tmp_path / "ssh_tunnel"
    f.write_text("script\n")
    assert conduit.remove_dangling_link(f)
    assert f.read_text() == "script\n"

def test_missing_path_is_ok(conduit: Conduit, tmp_path: pathlib.Path):
    assert conduit.remove_dangling_link(tmp_path / "absent")

def test_write_after_removal_makes_a_file(conduit: Conduit, tmp_path: pathlib.Path):
    # the write that failed on a reset gateway now succeeds
    link = tmp_path / "ssh_tunnel"
    link.symlink_to(tmp_path / "var-config" / "init.d" / "ssh_tunnel")
    assert not conduit.simplecmd(f"sh -c 'printf x > {link}'", False)
    assert conduit.remove_dangling_link(link)
    assert conduit.simplecmd(f"sh -c 'printf x > {link}'", False)
    assert link.read_text() == "x" and not link.is_symlink()

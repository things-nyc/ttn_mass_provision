##############################################################################
#
# Name: test_cm.py
#
# Function:
#       Tests for cm.py, with stand-ins for bin/run and
#       seed-gateway-state.sh that record how they were called.
#
# Copyright notice and license:
#       See LICENSE.md
#
# Author:
#       Terry Moore
#
##############################################################################

import argparse
import json
import os
import pathlib

import pytest

from ttn_mass_provision.cm import Cm

# a stand-in that writes its arguments, cwd and TTN_ORG to a log
FAKE = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps({"argv": sys.argv, "cwd": os.getcwd(),
                        "ttn_org": os.environ.get("TTN_ORG"),
                        "ttn_lw_config": os.environ.get("TTN_LW_CONFIG"),
                        "stdin": os.path.realpath("/proc/self/fd/0")}) + "\\n")
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
"""

@pytest.fixture
def cm(tmp_path: pathlib.Path, monkeypatch) -> Cm:
    cm_dir = tmp_path / "ttn-multitech-cm"
    tools_dir = tmp_path / "jumphost-gateway-tools"
    org_dir = tmp_path / "org"
    for p in (cm_dir / "bin" / "run", tools_dir / "seed-gateway-state.sh"):
        p.parent.mkdir(parents=True)
        p.write_text(FAKE)
        p.chmod(0o755)
    org_dir.mkdir()
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log"))
    options = argparse.Namespace(debug=False, verbose=False, noop=False)
    return Cm(cm_dir, tools_dir, org_dir, options)

def calls(cm: Cm) -> list[dict]:
    log = cm.cm_dir.parent / "log"
    return [json.loads(l) for l in log.read_text().splitlines()]

def test_check(cm: Cm):
    cm.check()
    (cm.tools_dir / "seed-gateway-state.sh").unlink()
    with pytest.raises(Cm.Error):
        cm.check()

def test_seed(cm: Cm):
    assert cm.seed(["ttn-nyc-00-08-00-4a-f7-c9"], "jumphost.ttni.tech")
    (c,) = calls(cm)
    assert c["argv"][1:] == [
        "-f", "-o", str(cm.org_dir), "-C", str(cm.cm_dir),
        "-H", "jumphost.ttni.tech", r"^ttn\-nyc\-00\-08\-00\-4a\-f7\-c9$"]

def test_apply(cm: Cm):
    assert cm.apply(["h1", "h2"])
    (c,) = calls(cm)
    assert c["argv"][1:] == ["make", "TARGET=h1,h2", "apply"]
    assert c["cwd"] == str(cm.cm_dir)
    assert c["ttn_org"] == str(cm.org_dir)
    assert (cm.org_dir / "catalog").is_dir()

def test_apply_failure(cm: Cm, monkeypatch):
    monkeypatch.setenv("FAKE_EXIT", "2")
    assert not cm.apply(["h1"])

def test_stdin_is_devnull(cm: Cm):
    # bin/run's ttn-lw-cli check would wait on a stdin pipe that stays
    # open. pytest puts /dev/null on fd 0, so put a pipe there instead.
    r, w = os.pipe()
    saved = os.dup(0)
    os.dup2(r, 0)
    try:
        assert cm.apply(["h1"])
    finally:
        os.dup2(saved, 0)
        for fd in (r, w, saved):
            os.close(fd)
    (c,) = calls(cm)
    assert c["stdin"] == "/dev/null"

def test_env(cm: Cm):
    cm.env = {"TTN_LW_CONFIG": "/x/ttn-lw-cli.yml"}
    assert cm.seed(["h1"], "jumphost.ttni.tech")
    assert cm.apply(["h1"])
    for c in calls(cm):
        assert c["ttn_lw_config"] == "/x/ttn-lw-cli.yml"

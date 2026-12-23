##############################################################################
#
# Name: test_preflight.py
#
# Function:
#       Tests for preflight.py, with a stand-in for the commands the
#       checks run.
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

from ttn_mass_provision import preflight

KEY = "ssh-ed25519 AAAAprovisioning Conduit provisioning key (remote access)"
OTHER = "ssh-rsa AAAAother me@host"
OPKEY = "ssh-rsa AAAAoperating ttni Conduit admin"
BOTH = KEY + "\n" + OPKEY + "\n"

def op_keys(url, run):
    return [OPKEY]
REPO = "git@gitlab-x.mcci.com:client/x/org-ttn-ithaca-gateways.git"

class Fake:
    """Answer each command by its program name; record the calls."""
    def __init__(self, **answers: tuple[int, str]):
        self.answers = answers
        self.calls: list[tuple[list[str], dict | None]] = []

    def __call__(self, args, env):
        self.calls.append((args, env))
        return self.answers.get(args[0].replace("-", "_"), (0, ""))

@pytest.fixture
def config(tmp_path: pathlib.Path) -> pathlib.Path:
    f = tmp_path / "ttn-lw-cli.yml"
    f.write_text("")
    return f

def test_all_good(config):
    run = Fake(ssh_add=(0, OTHER + "\n" + BOTH))
    assert preflight.run_checks(config, REPO, ["", KEY], apply=True, run=run, fetch_keys=op_keys, is_snap=False) == []
    (args, env), = [c for c in run.calls if c[0][0] == "ttn-lw-cli"]
    assert env == {"TTN_LW_CONFIG": str(config)}
    assert ["glab", "auth", "status", "--hostname", "gitlab-x.mcci.com"] in [c[0] for c in run.calls]

def test_ttn_lw_config(tmp_path):
    run = Fake(ssh_add=(0, BOTH))
    (p,) = preflight.run_checks(tmp_path / "none.yml", REPO, [KEY], apply=True, run=run,
                                fetch_keys=op_keys, is_snap=False)
    assert "no ttn-lw-cli config" in p and "--setup" in p
    assert not any(c[0][0] == "ttn-lw-cli" for c in run.calls)

def test_snap_refuses_dot_directory(tmp_path):
    hidden = tmp_path / ".cm" / "ttn-lw-cli.yml"
    hidden.parent.mkdir()
    hidden.write_text("")
    run = Fake(ssh_add=(0, BOTH))
    (p,) = preflight.run_checks(hidden, REPO, [KEY], apply=True, run=run, fetch_keys=op_keys, is_snap=True)
    assert "snap can't read" in p
    assert preflight.run_checks(hidden, REPO, [KEY], apply=True, run=run, fetch_keys=op_keys,
                                is_snap=False) == []

def test_ttn_lw_config_path(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    assert preflight.ttn_lw_config_path(tmp_path / "link") == tmp_path / "real" / "ttn-lw-cli.yml"

def test_choose_ttn_lw_config(tmp_path):
    cm = tmp_path / "cm"
    cm.mkdir()
    env = {"TTN_LW_CONFIG": "/from/env.yml"}
    saved = {"TTN_LW_CONFIG": "/from/file.yml"}
    assert preflight.choose_ttn_lw_config(cm, env, saved) == pathlib.Path("/from/env.yml")
    assert preflight.choose_ttn_lw_config(cm, {}, saved) == pathlib.Path("/from/file.yml")
    assert preflight.choose_ttn_lw_config(cm, {"TTN_LW_CONFIG": ""}, {}) == cm / "ttn-lw-cli.yml"
    # a relative value becomes absolute
    rel = preflight.choose_ttn_lw_config(cm, {"TTN_LW_CONFIG": "x.yml"}, {})
    assert rel.is_absolute() and rel.name == "x.yml"

def test_not_logged_in(config):
    (p,) = preflight.run_checks(config, REPO, [KEY], apply=True,
                                run=Fake(ttn_lw_cli=(1, ""), ssh_add=(0, BOTH)), fetch_keys=op_keys)
    assert "not logged in" in p and "--setup" in p

def test_missing_programs(config):
    problems = preflight.run_checks(config, REPO, [KEY], apply=True,
                                    run=Fake(ttn_lw_cli=(127, ""), docker=(127, ""),
                                             glab=(127, ""), ssh_add=(127, "")), fetch_keys=op_keys)
    assert len(problems) == 4

def test_docker_and_glab(config):
    problems = preflight.run_checks(config, REPO, [KEY], apply=True,
                                    run=Fake(docker=(1, ""), glab=(1, ""), ssh_add=(0, BOTH)), fetch_keys=op_keys)
    assert len(problems) == 2
    assert "Docker" in problems[0]
    assert "gitlab-x.mcci.com" in problems[1]

def test_agent_keys(config):
    run = Fake(ssh_add=(0, OTHER + "\n" + OPKEY))
    (p,) = preflight.run_checks(config, REPO, [KEY], apply=True, run=run, fetch_keys=op_keys, is_snap=False)
    assert "no provisioning key" in p and "Conduit provisioning key (remote access)" in p
    (p,) = preflight.run_checks(config, REPO, [KEY], apply=True,
                                run=Fake(ssh_add=(0, KEY)), fetch_keys=op_keys)
    assert "no operating key" in p and "ttni Conduit admin" in p
    problems = preflight.run_checks(config, REPO, [KEY], apply=True,
                                    run=Fake(ssh_add=(1, "The agent has no identities.\n")), fetch_keys=op_keys)
    assert len(problems) == 2
    (p,) = preflight.run_checks(config, REPO, [KEY], apply=True, run=Fake(ssh_add=(2, "")), fetch_keys=op_keys)
    assert "no ssh agent" in p
    # without apply, nobody logs in to the gateways as root
    assert preflight.run_checks(config, REPO, [KEY], apply=False, run=run,
                                fetch_keys=lambda u, r: pytest.fail("fetched")) == []

def test_org_keys_unavailable(config):
    run = Fake(ssh_add=(0, BOTH))
    (p,) = preflight.run_checks(config, REPO, [KEY], apply=True, run=run, fetch_keys=lambda u, r: None)
    assert "can't clone" in p
    (p,) = preflight.run_checks(config, REPO, [KEY], apply=True, run=run, fetch_keys=lambda u, r: [])
    assert "no authorized_keys" in p

def test_org_root_keys(tmp_path: pathlib.Path):
    (tmp_path / "a.yaml").write_text(
        "authorized_keys_v3_production_x:\n"
        "# yamllint disable rule:line-length\n"
        "  - 'ssh-rsa AAAAone first key'\n"
        '  - "ssh-ed25519 AAAAtwo"\n'
        "other_list:\n"
        "  - 'ssh-rsa AAAAnot-a-root-key x'\n"
        "  - plain\n")
    (tmp_path / "b.yml").write_text("authorized_keys:\n  - ssh-rsa AAAAthree third\n")
    (tmp_path / "c.txt").write_text("authorized_keys:\n  - 'ssh-rsa AAAAignored'\n")
    assert preflight.org_root_keys(tmp_path) == [
        "ssh-rsa AAAAone first key", "ssh-ed25519 AAAAtwo", "ssh-rsa AAAAthree third"]

@pytest.mark.parametrize("url,host", [
    ("git@gitlab-x.mcci.com:a/b.git", "gitlab-x.mcci.com"),
    ("gitlab-x.mcci.com:a/b.git", "gitlab-x.mcci.com"),
    ("ssh://git@gitlab-x.mcci.com:2222/a/b.git", "gitlab-x.mcci.com"),
    ("https://gitlab.com/a/b.git", "gitlab.com"),
])
def test_repo_host(url, host):
    assert preflight.repo_host(url) == host

def test_run_command():
    assert preflight.run_command(["no-such-program-x"]) == (127, "")
    assert preflight.run_command(["sh", "-c", "read x; echo $?"]) == (0, "1\n")

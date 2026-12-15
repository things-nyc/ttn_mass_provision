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
def config(tmp_path: pathlib.Path) -> str:
    f = tmp_path / "ttn-lw-cli.yml"
    f.write_text("")
    return str(f)

def test_all_good(config):
    run = Fake(ssh_add=(0, OTHER + "\n" + KEY + "\n"))
    assert preflight.run_checks(config, REPO, ["", KEY], apply=True, run=run) == []
    (args, env), = [c for c in run.calls if c[0][0] == "ttn-lw-cli"]
    assert env == {"TTN_LW_CONFIG": config}
    assert ["glab", "auth", "status", "--hostname", "gitlab-x.mcci.com"] in [c[0] for c in run.calls]

def test_ttn_lw_config(tmp_path):
    run = Fake(ssh_add=(0, KEY))
    (p,) = preflight.run_checks(None, REPO, [KEY], apply=True, run=run)
    assert "--setup" in p
    (p,) = preflight.run_checks(str(tmp_path / "none.yml"), REPO, [KEY], apply=True, run=run)
    assert "doesn't exist" in p
    assert not any(c[0][0] == "ttn-lw-cli" for c in run.calls)

def test_not_logged_in(config):
    (p,) = preflight.run_checks(config, REPO, [KEY], apply=True,
                                run=Fake(ttn_lw_cli=(1, ""), ssh_add=(0, KEY)))
    assert "not logged in" in p and "--setup" in p

def test_missing_programs(config):
    problems = preflight.run_checks(config, REPO, [KEY], apply=True,
                                    run=Fake(ttn_lw_cli=(127, ""), docker=(127, ""),
                                             glab=(127, ""), ssh_add=(127, "")))
    assert len(problems) == 4

def test_docker_and_glab(config):
    problems = preflight.run_checks(config, REPO, [KEY], apply=True,
                                    run=Fake(docker=(1, ""), glab=(1, ""), ssh_add=(0, KEY)))
    assert len(problems) == 2
    assert "Docker" in problems[0]
    assert "gitlab-x.mcci.com" in problems[1]

def test_agent_key(config):
    run = Fake(ssh_add=(0, OTHER))
    (p,) = preflight.run_checks(config, REPO, [KEY], apply=True, run=run)
    assert "Conduit provisioning key (remote access)" in p and "ssh-add" in p
    (p,) = preflight.run_checks(config, REPO, [KEY], apply=True,
                                run=Fake(ssh_add=(1, "The agent has no identities.\n")))
    assert "ssh-add" in p
    (p,) = preflight.run_checks(config, REPO, [KEY], apply=True, run=Fake(ssh_add=(2, "")))
    assert "no ssh agent" in p
    # without apply, nobody logs in to the gateways as root
    assert preflight.run_checks(config, REPO, [KEY], apply=False, run=run) == []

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

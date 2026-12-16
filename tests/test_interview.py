##############################################################################
#
# Name: test_interview.py
#
# Function:
#       Tests for interview.py (--setup), with stand-ins for the prompts
#       and for the commands it runs.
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

from ttn_mass_provision.envfile import read_env_file
from ttn_mass_provision.interview import Interview

KEY = "ssh-ed25519 AAAAprovisioning Conduit provisioning key (remote access)"
OPKEY = "ssh-rsa AAAAoperating ttni Conduit admin"
REPO = "git@gitlab-x.mcci.com:client/x/org.git"

class World:
    """Answers, commands and output for one interview."""
    def __init__(self, tmp_path: pathlib.Path, answers=(), secrets=(), logged_in=True,
                 glab_ok=True, agent=KEY + "\n" + OPKEY):
        self.tmp_path = tmp_path
        self.answers = list(answers)
        self.secrets = list(secrets)
        self.logged_in = logged_in
        self.glab_ok = glab_ok
        self.agent = agent
        self.interactions: list[tuple[list[str], dict | None, pathlib.Path | None]] = []
        self.output: list[str] = []

    def ask(self, prompt):
        return self.answers.pop(0)

    def ask_secret(self, prompt):
        return self.secrets.pop(0)

    def run(self, args, env):
        if args[0] == "ttn-lw-cli":
            return (0 if self.logged_in else 1), ""
        if args[0] == "glab":
            return (0 if self.glab_ok else 1), ""
        if args[0] == "ssh-add":
            return 0, self.agent
        return 0, ""

    def interact(self, args, env, cwd):
        self.interactions.append((args, env, cwd))
        if args[1] == "use":
            pathlib.Path(args[args.index("--config") + 1]).write_text("base: {}\n")
        elif args[1] == "login":
            self.logged_in = True
        elif args[0] == "glab":
            self.glab_ok = True
        return 0

    def interview(self, env_file: pathlib.Path, environ=None, is_snap=True) -> Interview:
        return Interview(env_file, REPO, [KEY], environ=environ or {}, ask=self.ask,
                         ask_secret=self.ask_secret, run=self.run, interact=self.interact,
                         is_snap=is_snap, out=self.output.append,
                         fetch_keys=lambda url, run: [OPKEY])

def test_first_time(tmp_path: pathlib.Path):
    config = tmp_path / "ttn" / "ttn-lw-cli.yml"
    w = World(tmp_path, answers=[str(config), ""], secrets=["pw", "pw"], logged_in=False, glab_ok=False)
    env_file = tmp_path / "cfg" / "env"
    assert w.interview(env_file).run() == 0
    assert read_env_file(env_file) == {"MLINUX_PASSWORD": "pw", "TTN_LW_CONFIG": str(config)}
    use, login, glab = w.interactions
    assert use == (["ttn-lw-cli", "use", "nam1.cloud.thethings.network", "--fetch-ca",
                    "--config", str(config), "--overwrite"], None, config.parent)
    assert login == (["ttn-lw-cli", "login", "--callback=false"], {"TTN_LW_CONFIG": str(config)}, None)
    assert glab[0] == ["glab", "auth", "login", "--hostname", "gitlab-x.mcci.com"]

def test_nothing_to_do(tmp_path: pathlib.Path):
    config = tmp_path / "ttn-lw-cli.yml"
    config.write_text("")
    env_file = tmp_path / "env"
    env_file.write_text(f"MLINUX_PASSWORD=pw\nTTN_LW_CONFIG={config}\n")
    env_file.chmod(0o600)
    before = env_file.read_text()
    w = World(tmp_path, answers=[""])
    assert w.interview(env_file).run() == 0
    assert w.interactions == []
    assert env_file.read_text() == before

def test_saves_config_from_environment(tmp_path: pathlib.Path):
    config = tmp_path / "ttn-lw-cli.yml"
    config.write_text("")
    w = World(tmp_path, secrets=["pw", "pw"])
    env_file = tmp_path / "env"
    assert w.interview(env_file, environ={"TTN_LW_CONFIG": str(config)}).run() == 0
    assert read_env_file(env_file)["TTN_LW_CONFIG"] == str(config)

def test_password_retries(tmp_path: pathlib.Path):
    config = tmp_path / "ttn-lw-cli.yml"
    config.write_text("")
    w = World(tmp_path, secrets=["", "a", "b", "c", "c"])
    env_file = tmp_path / "env"
    assert w.interview(env_file, environ={"TTN_LW_CONFIG": str(config)}).run() == 0
    assert read_env_file(env_file)["MLINUX_PASSWORD"] == "c"

def test_snap_refuses_dot_directory(tmp_path: pathlib.Path):
    good = tmp_path / "ttn-lw-cli.yml"
    good.write_text("")
    w = World(tmp_path, answers=[str(tmp_path / ".config" / "x.yml"), str(good)], secrets=["pw", "pw"])
    assert w.interview(tmp_path / "env").run() == 0
    assert any("can't read" in line for line in w.output)
    assert read_env_file(tmp_path / "env")["TTN_LW_CONFIG"] == str(good)

def test_reports_missing_key(tmp_path: pathlib.Path):
    config = tmp_path / "ttn-lw-cli.yml"
    config.write_text("")
    w = World(tmp_path, secrets=["pw", "pw"], agent="")
    assert w.interview(tmp_path / "env", environ={"TTN_LW_CONFIG": str(config)}).run() == 1
    assert any("ssh-add" in line for line in w.output)
    # what was asked for is saved even so
    assert read_env_file(tmp_path / "env")["MLINUX_PASSWORD"] == "pw"

def test_refuses_open_env_file(tmp_path: pathlib.Path):
    env_file = tmp_path / "env"
    env_file.write_text("MLINUX_PASSWORD=pw\n")
    env_file.chmod(0o644)
    w = World(tmp_path)
    assert w.interview(env_file).run() == 1
    assert "chmod 600" in w.output[0]

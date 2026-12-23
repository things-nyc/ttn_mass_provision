##############################################################################
#
# Name: interview.py
#
# Function:
#       The --setup interview: ask for the mLinux password if the env
#       file lacks it, and write it there; save TTN_LW_CONFIG from the
#       environment there too; create the ttn-lw-cli config if it is
#       missing; log ttn-lw-cli and glab in if needed; then run the same checks a provisioning
#       run makes. Run it again at any time; it asks only about what is
#       missing.
#
# Copyright notice and license:
#       See LICENSE.md
#
# Author:
#       Terry Moore
#
##############################################################################

#### imports ####
import getpass
import os
import pathlib
import tempfile
import subprocess
import sys
import typing

from . import preflight
from .envfile import Error as EnvFileError, read_env_file, update_env_file
from .password import ENV_VAR as PASSWORD_ENV_VAR

#### default offered at the prompt ####
DEFAULT_CLUSTER = "nam1"

class Interview():
    def __init__(self, env_file: pathlib.Path, ttn_lw_config: pathlib.Path,
                 environ_ttn_lw_config: str | None, repo_url: str,
                 authorized_keys: list[str], /,
                 ask: typing.Callable[[str], str] = input,
                 ask_secret: typing.Callable[[str], str] = getpass.getpass,
                 run: preflight.Runner = preflight.run_command,
                 interact: typing.Callable[[list[str], dict[str, str] | None, pathlib.Path | None], int] | None = None,
                 is_snap: bool | None = None,
                 out: typing.Callable[[str], None] = print,
                 fetch_keys: typing.Callable[[str, preflight.Runner], list[str] | None] = preflight.fetch_org_root_keys):
        self.env_file = env_file
        # the config this run uses (environment, env file, or the default
        # in the ttn-multitech-cm tree), and TTN_LW_CONFIG from the
        # environment, if set, which setup saves in the env file.
        self.ttn_lw_config = ttn_lw_config
        self.environ_ttn_lw_config = environ_ttn_lw_config
        self.repo_url = repo_url
        self.authorized_keys = authorized_keys
        self.ask = ask
        self.ask_secret = ask_secret
        self.run_check = run
        self.interact = interact or self._interact
        self.is_snap = preflight.ttn_lw_cli_is_snap() if is_snap is None else is_snap
        self.out = out
        self.fetch_keys = fetch_keys

    # run a command that talks to the user; return its exit status.
    @staticmethod
    def _interact(args: list[str], env: dict[str, str] | None, cwd: pathlib.Path | None) -> int:
        try:
            return subprocess.call(args, env=os.environ | (env or {}), cwd=cwd)
        except FileNotFoundError:
            return 127

    def _yes(self, question: str, default: bool = True) -> bool:
        answer = self.ask(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
        return default if answer == "" else answer.startswith("y")

    ##########################################################################
    # The mLinux password
    ##########################################################################
    def _password(self, saved: dict[str, str]) -> str | None:
        """Return a new password to save, or None to keep the saved one."""
        if saved.get(PASSWORD_ENV_VAR) and self._yes("The mLinux password is saved. Keep it?"):
            return None
        while True:
            first = self.ask_secret("mLinux password: ")
            if first == "":
                self.out("The password can't be empty.")
                continue
            if self.ask_secret("Again: ") == first:
                return first
            self.out("They don't match; try again.")

    ##########################################################################
    # The ttn-lw-cli config file
    ##########################################################################
    def _create_ttn_lw_config(self) -> bool:
        """Create self.ttn_lw_config if missing; return False on failure."""
        path = self.ttn_lw_config
        if path.is_file():
            self.out(f"ttn-lw-cli config: {path}")
            return True
        if self.is_snap and not preflight.snap_can_read(path):
            return False    # the checks at the end say why
        cluster = self.ask(f"The Things Network cluster [{DEFAULT_CLUSTER}]: ").strip() or DEFAULT_CLUSTER
        # ttn-lw-cli use writes .ttn-lw-cli.yml in the current directory,
        # which the snap can't read; write it in a new directory beside
        # the config and move it into place.
        with tempfile.TemporaryDirectory(prefix="ttn-lw-cli-use-", dir=path.parent) as tmp:
            status = self.interact(["ttn-lw-cli", "use", f"{cluster}.cloud.thethings.network"],
                                   None, pathlib.Path(tmp))
            written = pathlib.Path(tmp) / ".ttn-lw-cli.yml"
            if status != 0 or not written.is_file():
                self.out(f"ttn-lw-cli use couldn't create the config (exit {status}).")
                return False
            written.replace(path)
        self.out(f"Created {path}.")
        return True

    ##########################################################################
    # The interview
    ##########################################################################
    def run(self) -> int:
        try:
            saved = read_env_file(self.env_file)
        except EnvFileError as e:
            self.out(str(e))
            return 1
        self.out(f"Settings go in {self.env_file}.")

        updates: dict[str, str] = {}
        password = self._password(saved)
        if password is not None:
            updates[PASSWORD_ENV_VAR] = password
        if self.environ_ttn_lw_config and saved.get(preflight.TTN_LW_CONFIG_VAR) != str(self.ttn_lw_config):
            updates[preflight.TTN_LW_CONFIG_VAR] = str(self.ttn_lw_config)
        if updates:
            try:
                update_env_file(self.env_file, updates)
            except EnvFileError as e:
                self.out(str(e))
                return 1
            self.out(f"Saved {', '.join(updates)} in {self.env_file}.")
            if preflight.TTN_LW_CONFIG_VAR in updates:
                self.out(f"{preflight.TTN_LW_CONFIG_VAR} is {updates[preflight.TTN_LW_CONFIG_VAR]}.")

        config = self.ttn_lw_config
        if self._create_ttn_lw_config() and preflight.check_ttn_lw_cli(config, self.run_check):
            self.out("Log ttn-lw-cli in: open the URL it prints, sign in, and paste the code back.")
            self.interact(["ttn-lw-cli", "login", "--callback=false"],
                          {preflight.TTN_LW_CONFIG_VAR: str(config)}, None)

        host = preflight.repo_host(self.repo_url)
        if preflight.check_glab(host, self.run_check):
            self.out(f"Log glab in to {host}.")
            self.interact(["glab", "auth", "login", "--hostname", host], None, None)

        problems = preflight.run_checks(config, self.repo_url, self.authorized_keys,
                                        apply=True, run=self.run_check, fetch_keys=self.fetch_keys,
                                        is_snap=self.is_snap)
        if problems:
            self.out("Still to do; then run ttn_mass_provision --setup again:")
            for problem in problems:
                self.out(f"  - {problem}")
            return 1
        self.out("Setup is complete; every check passed.")
        return 0

def run_setup(env_file: pathlib.Path, ttn_lw_config: pathlib.Path,
              environ_ttn_lw_config: str | None, repo_url: str,
              authorized_keys: list[str]) -> int:
    if not sys.stdin.isatty():
        print("--setup asks questions; run it from a terminal.")
        return 1
    return Interview(env_file, ttn_lw_config, environ_ttn_lw_config, repo_url, authorized_keys).run()

### end of file ###

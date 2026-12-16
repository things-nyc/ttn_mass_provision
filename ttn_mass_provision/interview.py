##############################################################################
#
# Name: interview.py
#
# Function:
#       The --setup interview: ask for what the env file lacks (the
#       mLinux password, the ttn-lw-cli config file), write it there,
#       log ttn-lw-cli and glab in if needed, and then run the same
#       checks a provisioning run makes. Run it again at any time; it
#       asks only about what is missing.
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
import shutil
import subprocess
import sys
import typing

from . import preflight
from .envfile import TTN_LW_CONFIG_VAR, Error as EnvFileError, read_env_file, update_env_file
from .password import ENV_VAR as PASSWORD_ENV_VAR

#### defaults offered at the prompts ####
DEFAULT_TTN_LW_CONFIG = pathlib.Path.home() / "ttn-lw-cli" / "ttn-lw-cli.yml"
DEFAULT_CLUSTER = "nam1"

class Interview():
    def __init__(self, env_file: pathlib.Path, repo_url: str, authorized_keys: list[str], /,
                 environ: typing.Mapping[str, str] = os.environ,
                 ask: typing.Callable[[str], str] = input,
                 ask_secret: typing.Callable[[str], str] = getpass.getpass,
                 run: preflight.Runner = preflight.run_command,
                 interact: typing.Callable[[list[str], dict[str, str] | None, pathlib.Path | None], int] | None = None,
                 is_snap: bool | None = None,
                 out: typing.Callable[[str], None] = print,
                 fetch_keys: typing.Callable[[str, preflight.Runner], list[str] | None] = preflight.fetch_org_root_keys):
        self.env_file = env_file
        self.repo_url = repo_url
        self.authorized_keys = authorized_keys
        self.environ = environ
        self.ask = ask
        self.ask_secret = ask_secret
        self.run_check = run
        self.interact = interact or self._interact
        self.is_snap = self._ttn_lw_cli_is_snap() if is_snap is None else is_snap
        self.out = out
        self.fetch_keys = fetch_keys

    # run a command that talks to the user; return its exit status.
    @staticmethod
    def _interact(args: list[str], env: dict[str, str] | None, cwd: pathlib.Path | None) -> int:
        try:
            return subprocess.call(args, env=os.environ | (env or {}), cwd=cwd)
        except FileNotFoundError:
            return 127

    @staticmethod
    def _ttn_lw_cli_is_snap() -> bool:
        where = shutil.which("ttn-lw-cli")
        return where is not None and where.startswith("/snap/")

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
    def _snap_can_read(self, path: pathlib.Path) -> bool:
        # the snap can't read a file under a directory whose name starts
        # with a dot, nor one directly named like ~/.ttn-lw-cli.yml
        return not any(part.startswith(".") for part in path.parts)

    def _ttn_lw_config(self, saved: dict[str, str]) -> str | None:
        """Return a config path to save, or None to keep the saved one."""
        current = self.environ.get(TTN_LW_CONFIG_VAR) or saved.get(TTN_LW_CONFIG_VAR)
        if current and pathlib.Path(current).is_file():
            self.out(f"ttn-lw-cli config: {current}")
            return None if saved.get(TTN_LW_CONFIG_VAR) == current else current

        while True:
            answer = self.ask(f"ttn-lw-cli config file [{DEFAULT_TTN_LW_CONFIG}]: ").strip()
            path = pathlib.Path(answer or DEFAULT_TTN_LW_CONFIG).expanduser().absolute()
            if self.is_snap and not self._snap_can_read(path):
                self.out(f"The ttn-lw-cli snap can't read {path}: no directory or file "
                         "name in the path may start with a dot.")
                continue
            break

        if not path.is_file():
            cluster = self.ask(f"The Things Network cluster [{DEFAULT_CLUSTER}]: ").strip() or DEFAULT_CLUSTER
            path.parent.mkdir(parents=True, exist_ok=True)
            # --fetch-ca writes the CA file in the current directory
            status = self.interact(["ttn-lw-cli", "use", f"{cluster}.cloud.thethings.network",
                                    "--fetch-ca", "--config", str(path), "--overwrite"],
                                   None, path.parent)
            if status != 0 or not path.is_file():
                self.out(f"ttn-lw-cli couldn't create {path} (exit {status}).")
                return str(path) if path.is_file() else None
        return str(path)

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
        config = self._ttn_lw_config(saved)
        if config is not None:
            updates[TTN_LW_CONFIG_VAR] = config
        if updates:
            try:
                update_env_file(self.env_file, updates)
            except EnvFileError as e:
                self.out(str(e))
                return 1
            self.out(f"Saved {', '.join(updates)} in {self.env_file}.")

        config = config or self.environ.get(TTN_LW_CONFIG_VAR) or saved.get(TTN_LW_CONFIG_VAR)
        if config and pathlib.Path(config).is_file() and preflight.check_ttn_lw_cli(config, self.run_check):
            self.out("Log ttn-lw-cli in: open the URL it prints, sign in, and paste the code back.")
            self.interact(["ttn-lw-cli", "login", "--callback=false"], {TTN_LW_CONFIG_VAR: config}, None)

        host = preflight.repo_host(self.repo_url)
        if preflight.check_glab(host, self.run_check):
            self.out(f"Log glab in to {host}.")
            self.interact(["glab", "auth", "login", "--hostname", host], None, None)

        problems = preflight.run_checks(config, self.repo_url, self.authorized_keys,
                                        apply=True, run=self.run_check, fetch_keys=self.fetch_keys)
        if problems:
            self.out("Still to do; then run ttn_mass_provision --setup again:")
            for problem in problems:
                self.out(f"  - {problem}")
            return 1
        self.out("Setup is complete; every check passed.")
        return 0

def run_setup(env_file: pathlib.Path, repo_url: str, authorized_keys: list[str]) -> int:
    if not sys.stdin.isatty():
        print("--setup asks questions; run it from a terminal.")
        return 1
    return Interview(env_file, repo_url, authorized_keys).run()

### end of file ###

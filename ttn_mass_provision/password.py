##############################################################################
#
# Name: password.py
#
# Function:
#       Find the password for logging in to the Conduits' mLinux without
#       putting it on the command line, where shell history and ps would
#       show it.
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
import sys

#### the variable that holds the mLinux password ####
ENV_VAR = "MLINUX_PASSWORD"

class Error(Exception):
    """ raised for a password file that group or others can access """
    pass

def default_env_file(environ=os.environ) -> pathlib.Path:
    """Return ~/.config/ttn_mass_provision/env, or the same under $XDG_CONFIG_HOME."""
    base = environ.get("XDG_CONFIG_HOME") or str(pathlib.Path.home() / ".config")
    return pathlib.Path(base) / "ttn_mass_provision" / "env"

def read_env_file(path: pathlib.Path) -> dict[str, str]:
    """Read KEY=VALUE lines from path.

    Blank lines and lines starting with # are skipped; a leading
    "export " is allowed, and one pair of matching quotes around the
    value is removed. A missing file gives an empty dict. A file that
    group or others can access raises Error.
    """
    result: dict[str, str] = {}
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return result
    if mode & 0o077:
        raise Error(f"{path} can be read by others; run: chmod 600 {path}")

    for line in path.read_text().splitlines():
        line = line.strip()
        if line == "" or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        if sep == "":
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        result[key.strip()] = value
    return result

def find_password(given: str | None, env_file: pathlib.Path,
                  environ=os.environ, stdin=sys.stdin, prompt=getpass.getpass) -> str | None:
    """Return the mLinux password from the first place that has one.

    In order: --password (given), MLINUX_PASSWORD in the environment,
    MLINUX_PASSWORD in env_file, and a prompt without echo if stdin is a
    terminal. None if none of them gives one.
    """
    if given:
        return given
    if environ.get(ENV_VAR):
        return environ[ENV_VAR]
    value = read_env_file(env_file).get(ENV_VAR)
    if value:
        return value
    if stdin.isatty():
        return prompt("mLinux password: ") or None
    return None

### end of file ###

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

from .envfile import Error, default_env_file, read_env_file

#### the variable that holds the mLinux password ####
ENV_VAR = "MLINUX_PASSWORD"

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

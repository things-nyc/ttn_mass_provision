##############################################################################
#
# Name: preflight.py
#
# Function:
#       Check, before a run changes anything on the jumphost or a gateway,
#       that the later steps will find what they need: the ttn-lw-cli
#       config and login, Docker, glab, and a key the gateways accept in
#       the ssh agent. Each check returns None, or a message that says
#       what to do.
#
# Copyright notice and license:
#       See LICENSE.md
#
# Author:
#       Terry Moore
#
##############################################################################

#### imports ####
import os
import pathlib
import re
import subprocess
import typing

#### a check runs a command and gets its exit status and stdout ####
Runner = typing.Callable[[list[str], dict[str, str] | None], tuple[int, str]]

SETUP_HINT = "run: ttn_mass_provision --setup"

def run_command(args: list[str], env: dict[str, str] | None = None) -> tuple[int, str]:
    """Run args with stdin from /dev/null; return (exit status, stdout).

    A missing program gives 127, and a command that takes more than a
    minute gives 124, as the shell and timeout(1) do.
    """
    try:
        result = subprocess.run(args, env=os.environ | (env or {}), stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        return 127, ""
    except subprocess.TimeoutExpired:
        return 124, ""
    return result.returncode, result.stdout

def check_ttn_lw_config(path: str | None) -> str | None:
    if not path:
        return f"TTN_LW_CONFIG is not set in the environment or the env file; {SETUP_HINT}"
    if not pathlib.Path(path).is_file():
        return f"TTN_LW_CONFIG names {path}, which doesn't exist; {SETUP_HINT}"
    return None

def check_ttn_lw_cli(path: str, run: Runner = run_command) -> str | None:
    status, _ = run(["ttn-lw-cli", "--log.level", "error", "gateway", "list", "--limit", "1"],
                    {"TTN_LW_CONFIG": path})
    if status == 127:
        return "ttn-lw-cli is not installed; bin/run needs it"
    if status != 0:
        return f"ttn-lw-cli (config {path}) is not logged in; {SETUP_HINT}"
    return None

def check_docker(run: Runner = run_command) -> str | None:
    status, _ = run(["docker", "version", "--format", "{{.Server.Version}}"], None)
    if status == 127:
        return "docker is not installed; bin/run needs it"
    if status != 0:
        return "can't reach the Docker daemon; bin/run needs it"
    return None

def repo_host(repo_url: str) -> str:
    """Return the host of a git URL: git@host:path or scheme://[user@]host[:port]/path."""
    m = re.match(r"^[a-z+]+://(?:[^@/]*@)?([^:/]+)", repo_url) or re.match(r"^(?:[^@]*@)?([^:/]+):", repo_url)
    if m is None:
        raise ValueError(f"can't find the host in {repo_url}")
    return m.group(1)

def check_glab(host: str, run: Runner = run_command) -> str | None:
    status, _ = run(["glab", "auth", "status", "--hostname", host], None)
    if status == 127:
        return "glab is not installed; it opens and merges the org repo's merge request"
    if status != 0:
        return f"glab is not logged in to {host}; {SETUP_HINT}"
    return None

def _key_blob(line: str) -> str | None:
    # "type base64 [comment]" -> base64; None for blanks and comments
    fields = line.split()
    if len(fields) < 2 or line.lstrip().startswith("#"):
        return None
    return fields[1]

def check_agent_key(authorized_keys: list[str], run: Runner = run_command) -> str | None:
    """None if the ssh agent holds a key the gateways accept for root."""
    wanted = {b: line.strip() for line in authorized_keys if (b := _key_blob(line))}
    status, out = run(["ssh-add", "-L"], None)
    if status == 2 or status == 127:
        return "no ssh agent; start one and load the provisioning key with ssh-add"
    held = {_key_blob(line) for line in out.splitlines()}
    if held & wanted.keys():
        return None
    names = "; ".join(" ".join(k.split()[2:]) or k.split()[0] for k in wanted.values())
    return ("the ssh agent doesn't hold a key the gateways accept for root "
            f"({names}); load it with: ssh-add <its private key file>, then run again")

def run_checks(ttn_lw_config: str | None, repo_url: str, authorized_keys: list[str], /,
               apply: bool, run: Runner = run_command) -> list[str]:
    """Return the problems found; an empty list means go ahead."""
    problems: list[str | None] = []
    problems.append(check_ttn_lw_config(ttn_lw_config))
    if problems[-1] is None:
        problems.append(check_ttn_lw_cli(typing.cast(str, ttn_lw_config), run))
    problems.append(check_docker(run))
    problems.append(check_glab(repo_host(repo_url), run))
    if apply:
        problems.append(check_agent_key(authorized_keys, run))
    return [p for p in problems if p is not None]

### end of file ###

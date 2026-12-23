##############################################################################
#
# Name: preflight.py
#
# Function:
#       Check, before a run changes anything on the jumphost or a gateway,
#       that the later steps will find what they need: the ttn-lw-cli
#       config in the ttn-multitech-cm tree and its login, Docker, glab,
#       and the keys the ssh agent must
#       hold: the provisioning key, which logs in until the playbook
#       replaces root's keys, and an operating key from the org repo's
#       lists, which logs in after that. Each check returns None, or a
#       message that says what to do.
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
import shutil
import subprocess
import tempfile
import typing

#### a check runs a command and gets its exit status and stdout ####
Runner = typing.Callable[[list[str], dict[str, str] | None], tuple[int, str]]

SETUP_HINT = "run: ttn_mass_provision --setup"

#### the ttn-lw-cli config file, in the ttn-multitech-cm tree ####
TTN_LW_CONFIG_VAR = "TTN_LW_CONFIG"
TTN_LW_CONFIG_NAME = "ttn-lw-cli.yml"

def ttn_lw_config_path(cm_dir: pathlib.Path) -> pathlib.Path:
    """Return the absolute path of the ttn-lw-cli config in cm_dir."""
    return pathlib.Path(os.path.realpath(cm_dir)) / TTN_LW_CONFIG_NAME

def conflicting_ttn_lw_config(expected: pathlib.Path, sources: dict[str, str | None]) -> str | None:
    """Return a message if any source names a config other than expected.

    sources maps a description ("the environment") to the TTN_LW_CONFIG
    value found there, or None. bin/run and ttn-lw-cli would use a
    TTN_LW_CONFIG from the environment, so a different file there means
    the run would log in one way and register gateways another.
    """
    for where, value in sources.items():
        if value and os.path.realpath(value) != os.path.realpath(expected):
            return (f"{TTN_LW_CONFIG_VAR} in {where} names {value}, but ttn_mass_provision "
                    f"uses {expected}, the file in the ttn-multitech-cm tree (--cm-dir); "
                    f"unset {TTN_LW_CONFIG_VAR} or set it to {expected}")
    return None

def ttn_lw_cli_is_snap() -> bool:
    where = shutil.which("ttn-lw-cli")
    return where is not None and where.startswith("/snap/")

def snap_can_read(path: pathlib.Path) -> bool:
    """The ttn-lw-cli snap can't read a file whose path has a name starting with a dot."""
    return not any(part.startswith(".") for part in path.parts)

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

def check_ttn_lw_config(path: pathlib.Path, is_snap: bool) -> str | None:
    if is_snap and not snap_can_read(path):
        return (f"the ttn-lw-cli snap can't read {path}: no name in the path may start "
                "with a dot; use a ttn-multitech-cm checkout elsewhere (--cm-dir)")
    if not path.is_file():
        return f"there is no ttn-lw-cli config {path}; {SETUP_HINT}"
    return None

def check_ttn_lw_cli(path: pathlib.Path, run: Runner = run_command) -> str | None:
    status, _ = run(["ttn-lw-cli", "--log.level", "error", "gateway", "list", "--limit", "1"],
                    {TTN_LW_CONFIG_VAR: str(path)})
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

def _key_names(keys: typing.Iterable[str]) -> str:
    return "; ".join(" ".join(k.split()[2:]) or k.split()[0] for k in keys)

def check_agent_keys(provisioning_keys: list[str], operating_keys: list[str],
                     run: Runner = run_command) -> list[str]:
    """Check that the ssh agent holds a provisioning key and an operating key.

    The program installs the provisioning keys for root on each gateway,
    and the playbook logs in with one of them until it replaces root's
    keys with the org's list (operating_keys); it logs in with one of
    those after that.
    """
    status, out = run(["ssh-add", "-L"], None)
    if status == 2 or status == 127:
        return ["no ssh agent; start one, and load the provisioning key and an operating key with ssh-add"]
    held = {_key_blob(line) for line in out.splitlines()}
    problems = []
    for what, keys, when in (
            ("provisioning", provisioning_keys, "until the playbook replaces root's keys"),
            ("operating", operating_keys, "after the playbook replaces root's keys")):
        wanted = {b: line.strip() for line in keys if (b := _key_blob(line))}
        if not held & wanted.keys():
            problems.append(f"the ssh agent holds no {what} key ({_key_names(wanted.values())}); "
                            f"the playbook logs in with one {when}. Load one with: "
                            "ssh-add <its private key file>, then run again")
    return problems

def org_root_keys(group_vars: pathlib.Path) -> list[str]:
    """Return the keys in the authorized_keys* lists of the files in group_vars.

    These are the keys the playbook installs for root. Each list is a
    top-level key whose name starts with authorized_keys, followed by
    items of the form - 'ssh-ed25519 AAAA... comment'.
    """
    keys: list[str] = []
    for f in sorted(group_vars.glob("*.y*ml")):
        in_list = False
        for line in f.read_text().splitlines():
            if m := re.match(r"^([A-Za-z_][\w-]*)\s*:", line):
                in_list = m.group(1).startswith("authorized_keys")
            elif in_list and (m := re.match(r"""^\s*-\s*(['"]?)(.*)\1\s*$""", line)):
                if _key_blob(m.group(2)):
                    keys.append(m.group(2).strip())
    return keys

def fetch_org_root_keys(repo_url: str, run: Runner = run_command) -> list[str] | None:
    """Return org_root_keys() from a shallow clone of the org repo; None if the clone fails."""
    with tempfile.TemporaryDirectory(prefix="ttn_mass_provision-keys-") as tmp:
        status, _ = run(["git", "clone", "-q", "--depth", "1", repo_url, tmp], None)
        if status != 0:
            return None
        return org_root_keys(pathlib.Path(tmp) / "inventory" / "group_vars")

def run_checks(ttn_lw_config: pathlib.Path, repo_url: str, authorized_keys: list[str], /,
               apply: bool, run: Runner = run_command,
               fetch_keys: typing.Callable[[str, Runner], list[str] | None] = fetch_org_root_keys,
               is_snap: bool | None = None) -> list[str]:
    """Return the problems found; an empty list means go ahead."""
    if is_snap is None:
        is_snap = ttn_lw_cli_is_snap()
    problems: list[str | None] = []
    problems.append(check_ttn_lw_config(ttn_lw_config, is_snap))
    if problems[-1] is None:
        problems.append(check_ttn_lw_cli(ttn_lw_config, run))
    problems.append(check_docker(run))
    problems.append(check_glab(repo_host(repo_url), run))
    if apply:
        operating_keys = fetch_keys(repo_url, run)
        if operating_keys is None:
            problems.append(f"can't clone {repo_url} to read the operating keys")
        elif not operating_keys:
            problems.append(f"no authorized_keys lists in {repo_url} inventory/group_vars")
        else:
            problems.extend(check_agent_keys(authorized_keys, operating_keys, run))
    return [p for p in problems if p is not None]

### end of file ###

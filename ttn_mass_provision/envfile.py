##############################################################################
#
# Name: envfile.py
#
# Function:
#       Read and update the env file of KEY=VALUE lines that holds this
#       program's settings and secrets (the mLinux password, the
#       ttn-lw-cli config file), so that nothing has to be set in the
#       shell or typed on the command line.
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

#### the variable that names the ttn-lw-cli config file ####
TTN_LW_CONFIG_VAR = "TTN_LW_CONFIG"

class Error(Exception):
    """ raised for an env file that group or others can access """
    pass

def default_env_file(environ=os.environ) -> pathlib.Path:
    """Return ~/.config/ttn_mass_provision/env, or the same under $XDG_CONFIG_HOME."""
    base = environ.get("XDG_CONFIG_HOME") or str(pathlib.Path.home() / ".config")
    return pathlib.Path(base) / "ttn_mass_provision" / "env"

def _parse_line(line: str) -> tuple[str, str] | None:
    line = line.strip()
    if line == "" or line.startswith("#"):
        return None
    if line.startswith("export "):
        line = line[len("export "):].lstrip()
    key, sep, value = line.partition("=")
    if sep == "":
        return None
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return key.strip(), value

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
        pair = _parse_line(line)
        if pair is not None:
            result[pair[0]] = pair[1]
    return result

def _quote(key: str, value: str) -> str:
    # read_env_file removes one pair of matching quotes and knows no
    # escapes, so pick a quote the value doesn't contain.
    if "\n" in value:
        raise Error(f"{key}: a value can't contain a newline")
    for q in "'\"":
        if q not in value:
            return q + value + q
    raise Error(f"{key}: a value can't contain both ' and \"")

def update_env_file(path: pathlib.Path, values: dict[str, str]) -> None:
    """Set each KEY=VALUE of values in path, keeping its other lines.

    Existing lines for a key are replaced in place; new keys go at the
    end. The file is written to a temporary file with mode 600 and
    renamed over path, and its directory is created with mode 700.
    """
    lines: list[str] = []
    if path.exists():
        read_env_file(path)         # refuse a file others can read
        lines = path.read_text().splitlines()

    done: set[str] = set()
    for i, line in enumerate(lines):
        pair = _parse_line(line)
        if pair is not None and pair[0] in values:
            lines[i] = f"{pair[0]}={_quote(pair[0], values[pair[0]])}"
            done.add(pair[0])
    lines += [f"{k}={_quote(k, v)}" for k, v in values.items() if k not in done]

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.unlink(missing_ok=True)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(temp, path)

def find_ttn_lw_config(env_file: pathlib.Path, environ=os.environ) -> str | None:
    """Return TTN_LW_CONFIG from the environment, else from env_file, else None."""
    return environ.get(TTN_LW_CONFIG_VAR) or read_env_file(env_file).get(TTN_LW_CONFIG_VAR) or None

### end of file ###

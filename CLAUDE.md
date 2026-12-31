# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`ttn_mass_provision` is a CLI that prepares MultiTech Conduit gateways (running TTN Ithaca mLinux) on a local Ethernet segment so that `ttn-multitech-cm` (Ansible) can manage them through a jumphost (`jumphost.ttni.tech`). It finds the Conduits, reads their identity over ssh, creates a matching user on the jumphost, and installs a reverse ssh tunnel on each Conduit. It implements the procedure in `HOWTO-MASS-PROVISION.md` of `terrillmoore/conduit-mfg`.

## Commands

The project uses uv; Python 3.11 or later.

```bash
uv sync                                   # create .venv from uv.lock
uv run ttn_mass_provision --help
uv run ttn_mass_provision --setup                     # interview that fills in the env file
uv run ttn_mass_provision -v                          # normal run; prompts for the password
uv run ttn_mass_provision -M 192.168.12.5,192.168.12.6 -d
uv lock --upgrade                         # or: make lock
uv build                                  # or: make build; output in dist/
```

`uv run pytest` runs the tests in `tests/`, which cover the inventory edits in `orgrepo.py`, the env file (`envfile.py`, `password.py`), `Conduit.remove_dangling_link()` (run in a local shell), the `--reflash` image checks and U-Boot dialog (`test_reflash.py`, against a simulated board on a fake serial port), and, with stand-ins for the commands and prompts, `cm.py`, `preflight.py` and the `--setup` interview. There is no linter configuration. A real run needs Conduits on the local network and an ssh agent that can log in to the jumphost and `sudo` there; `--help` and `--version` are the only checks possible without them.

The arp-based Conduit search runs a `sh` loop of `ping` plus `arp -an` on the local host, so a full run needs Linux or macOS. `-M` (`--manual`) skips that search.

## Architecture

`__main__.main()` builds `app.App`, whose `run()` executes a fixed sequence of steps. Each step loops over all Conduits or jumphosts and returns `bool`; the first failure logs an error and ends the run with status 1. The order in `App.run()`:

1. reach each jumphost by ssh;
2. find Conduits (arp scan of `--address`, default `192.168.12.0/24`, matching MultiTech MAC prefix `00:08:00`; or the `-M` list);
3. check ssh login to each Conduit (`-S` skips failures instead of stopping);
4. read MAC, product ID (`mts-io-sysfs show product-id`), ssh host key, and LoRa EUI-64 from each Conduit;
5. on the jumphost, create the org's gateway group and one user per Conduit, named `{org prefix}{mac}`, with the Conduit's host key in its `authorized_keys`;
6. on each Conduit, install `ssh_tunnel` as `/etc/init.d/ssh_tunnel`, write `/etc/default/ssh_tunnel` (first removing either path if it is a link whose target is missing, as after a factory reset empties `/var/config`), add `conduit_authorized_keys.pub` to root's keys under `/var/config/home/root/.ssh`, and start the tunnel;
7. record the gateways in the org's inventory repository (`orgrepo.py`): clone `repo_url` into `--workdir` or a temporary directory, write `host_vars` from `hostvars_template.yml` and the `hosts` line, then commit, push a branch `mass-provision/<hash of the hostnames>` and open a merge request with `glab`. `--noop` commits in the clone but doesn't push.
8. seed each gateway's record on the jumphost (`seed-gateway-state.sh -f` from `--tools-dir`), then run `bin/run make TARGET=<gateways> apply` in `--cm-dir`, both with `TTN_ORG` set to the clone, so they see the merge request's branch before it merges (`cm.py`). `--no-apply` stops after the seed; `--noop` skips both.
9. merge the merge request (`OrgRepo.merge()`: `glab mr merge <branch> --sha <HEAD>`, which waits for the org repo's pipeline), unless the apply failed. The org repo's master is the record of provisioned gateways; there is no review step, since the person running the tool may be the only one awake.

Before step 1 (unless `--noop`), the run checks the two checkouts, then `preflight.run_checks()`: the ttn-lw-cli config (`preflight.choose_ttn_lw_config()`: `TTN_LW_CONFIG` from the environment, then the env file, then `ttn-lw-cli.yml` in `--cm-dir`) exists, the snap can read it, and `ttn-lw-cli` is logged in with it, Docker runs, `glab` is logged in to the org repo's host, and, with apply, the ssh agent holds a provisioning key (from `conduit_authorized_keys.pub`, which root accepts until the playbook replaces its keys) and an operating key (from the `authorized_keys*` lists in the org repo's `inventory/group_vars`, read from a shallow clone by `fetch_org_root_keys()`). Each failed check logs what to do; any failure ends the run before it changes anything.

`--reflash` (`reflash.py`, `App.run_reflash()`) also runs instead of the steps, needs no password, and touches no jumphost or repo. It works on one MTCDT through its serial console (pyserial): `fetch_image()` downloads and checks the upgrade image (a tar of `uImage.bin`, `rootfs.jffs2`, their `.md5` files and `model`) and `stage_image()` copies the two images under `--tftp-root`. `Reflasher` then drives U-Boot: `power_on_to_prompt()` waits for the banner, sends Ctrl-C until the prompt (bootdelay is 0, so U-Boot checks for a key only once), and reads product-id and mac-addr from the banner; `flash()` sets `ipaddr`/`serverip` (and `ethaddr` if unset), and for each image `tftp`s it, checks the byte count, fills the rest of its last NAND page with 0xff (only that tail: U-Boot doesn't service the AT91 watchdog during `mw.b`, and filling the whole 51 MB rootfs buffer let the watchdog reset the board), erases the partition and writes it with plain `nand write` (not `write.trimffs`, which on this U-Boot writes nothing when it must skip a bad block, yet reports OK), then reads the root filesystem back and compares U-Boot's `crc32` with `padded_crc32()` of the image, erases the config partition and runs `saveenv`; `boot()` adds `--boot-args` to `bootargs` without saving them, waits for `login: `, and on a panic reports any "Failed to execute" line. `Console.expect()` watches for failure patterns as well as the prompt, since U-Boot's TFTP retries forever. The NAND offsets are constants in `reflash.py`, taken from the mLinux 5.3.31 partition table; the root partition is 128 MB, and the "User data" partition after it is left alone.

`--setup` (`interview.py`) runs instead of the steps: it asks for `MLINUX_PASSWORD` if the env file lacks it, and saves `TTN_LW_CONFIG` from the environment if set, writing both with `envfile.update_env_file()`; creates the config file if missing (`ttn-lw-cli use` writes `.ttn-lw-cli.yml` in a scratch directory beside it, which is then moved into place); runs `ttn-lw-cli login --callback=false` and `glab auth login` if their checks fail, then runs the same checks. The goal is a run that needs nothing set in the shell.

Port numbering: the gateway's jumphost UID is also its reverse-tunnel port. The autossh keepalive port is `(uid - 20000) * 2 + 40000` (`Constants.JUMPHOST_FIRST_UID`, `JUMPHOST_FIRST_KEEPALIVE`). `useradd` gets `UID_MIN=20000`, so the jumphost assigns the UID.

ssh layers:
- `ConduitSsh` (`conduit_ssh.py`) logs in with `--username` (default `mtadm`) and the password, with the ssh agent disabled. `password.py` finds the password: `--password`, `MLINUX_PASSWORD` in the environment, then in `~/.config/ttn_mass_provision/env` (`--env-file`; refused if group or others can access it), then a prompt. `envfile.py` reads and writes that file. Argument parsing picks the config with `preflight.choose_ttn_lw_config()`; `App.cm_env()` passes it as `TTN_LW_CONFIG` to everything `Cm` runs.
- `JumphostSsh` (`jumphost_ssh.py`) logs in as the local user through the ssh agent and uses passwordless `sudo`.
- Both wrap `fabric.Connection`, with `run.in_stream` off: Fabric otherwise copies our stdin to the command and closes the command's stdin at our EOF, and `sudo` then exits before the password watcher can answer it.
- Local commands (`cm.py`, `orgrepo.py`, `preflight.py`) get `/dev/null` as stdin: `ttn-lw-cli` reads stdin when it is a pipe, so `bin/run`'s login check would wait on ours.
- The ssh wrappers' `do()` and `sudo()` return `None` on an exception and a `fabric.Result` (with `warn=True`) otherwise, so callers check `answer == None or not answer.ok`.
- `--noop` passes `dry=True` only to `sudo()`; read-only `do()` commands still run.

Data files, loaded from the package with `importlib.resources` (so they must stay listed in `[tool.setuptools.package-data]` in `pyproject.toml`):
- `settings.json` holds `product_id_map` (Conduit product ID to device class/type and cellular flag), `organizations` (hostname prefix, inventory repository URL, default inventory groups for gateways with and without a modem, jumphost list), and `jumphosts`. A Conduit whose product ID is missing from `product_id_map` stops the run; adding a new model means adding an entry there.
- `ssh_tunnel` is the init script copied to each Conduit.
- `conduit_authorized_keys.pub` holds the admin keys installed for root on each Conduit.
- `hostvars_template.yml` is the `host_vars` file for a new gateway, filled in with `str.format` (so Jinja braces are doubled).

`App` keeps `settings.json` as a plain dict and builds the dataclasses in `settings.py` (`Organization`, `JumphostAttributes`, `ProductAttributes`) from it when needed, filling defaults first and then overlaying the JSON values.

`orgrepo.py` edits `inventory/hosts` as text, not through a parser, so comments and layout survive; comment lines after a group's last host belong to the next group. Exactly one jumphost per organization is allowed, although the loops are written for several.

Nothing imports `atomicfile.py`.

## Conventions

- The version lives only in `ttn_mass_provision/__version__.py`, spelled in PEP 440 form (`0.9.0rc4`); `pyproject.toml` reads it dynamically.
- Each module sets its own logger level from `options.debug` / `options.verbose`. Error messages for common failures tell the user what to check (ssh agent, jumphost `sudo`, gateway DNS).
- Files start with the `####` banner block (Name, Function, Copyright notice and license, Author). The license is MIT (`LICENSE.md`).

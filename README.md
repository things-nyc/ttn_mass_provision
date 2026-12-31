# `ttn_mass_provision`

`ttn_mass_provision` is used to provision one or more MultiTech Conduits with TTN-Ithaca firmware, typically one with fresh firmware after a deployment. It configures the Conduit to connect to a jumphost (typically `jumphost.ttni.tech`) and sets up files needed for use with the [IthacaThings administration system][1] by Jeff Honig.

[1]: https://github.com/IthacaThings/ttn-multitech-cm
[2]: https://github.com/terrillmoore/conduit-mfg.git
[3]: https://github.com/terrillmoore/conduit-mfg/blob/master/HOWTO-MASS-PROVISION.md

<!-- markdownlint-disable MD033 -->
<!-- markdownlint-disable MD004 -->
<!-- don't complain about starting bulleted list with '*' -->
<!-- markdownlint-capture -->
<!-- markdownlint-disable -->
<!-- TOC depthFrom:2 updateOnSave:true -->

- [Introduction](#introduction)
    - [Preconditions](#preconditions)
    - [Post conditions](#post-conditions)
- [Logistics](#logistics)
    - [Set up this script with uv](#set-up-this-script-with-uv)
- [Running the program](#running-the-program)
    - [Setup](#setup)
    - [Provisioning](#provisioning)
- [Important gotchas](#important-gotchas)
- [Meta](#meta)
    - [Git repo (for code and issues)](#git-repo-for-code-and-issues)
    - [Author](#author)
    - [Status](#status)
    - [Future Directions](#future-directions)
    - [Prerequisites](#prerequisites)
    - [License](#license)

<!-- /TOC -->
<!-- markdownlint-restore -->
<!-- Due to a bug in Markdown TOC, the table is formatted incorrectly if tab indentation is set other than 4. Due to another bug, this comment must be *after* the TOC entry. -->

## Introduction

Connecting a gateway to the jumphost in a consistend way is a complicated multi-step process. Although there is an effective procedure given in [`HOWTO-MASS-PROVISION.md`][3] in [`conduit-mfg`][2], the procedure is long, error prone, and not suitable for common use.

This application implements that procedure, up to but not including invoking Ansible to do the mass provisioning for the set of gateways. It records each gateway in the organization's inventory repository with a merge request.

### Preconditions

* One or more MultiTech Conduits running TTN Ithaca mLinux connected to a local Ethernet network.  The network must have connectivity to the cloud.
* A Unix system connected to the same local Ethernet network. The Unix system will be used to run this program.
* Knowledge of the mLinux password for the Conduits (`--setup` saves it).
* In your ssh agent, two keys:
    * a provisioning key: the private key for one of the public keys in `ttn_mass_provision/conduit_authorized_keys.pub`. The program installs those keys for `root` on each Conduit, and the playbook logs in with one of them until it replaces root's keys;
    * an operating key: the private key for one of the keys in the `authorized_keys*` lists in the org repo's `inventory/group_vars`. The playbook installs those for `root`, and logs in with one of them from then on.
* Access to `jumphost.ttni.tech`, with `sudo` privileges.
* Permission to push branches to, and merge merge requests in, the organization's inventory repository on gitlab-x (`repo_url` in `settings.json`), with an ssh key in your agent.
* [`glab`](https://gitlab.com/gitlab-org/cli) (`--setup` logs it in to gitlab-x).
* Checkouts of [ttn-multitech-cm](https://github.com/IthacaThings/ttn-multitech-cm) and [jumphost-gateway-tools](https://github.com/terrillmoore/jumphost-gateway-tools), by default beside the current directory (`--cm-dir`, `--tools-dir`), with what `bin/run` needs: Docker, and [`ttn-lw-cli`](https://www.thethingsindustries.com/docs/getting-started/cli/installing-cli/) with rights to register gateways for the organization (`--setup` creates its config file and logs it in).

### Post conditions

If successful, this script establishes the following post conditions.

1. It is possible to connect to each Conduit via the jumphost.

2. Each Conduit is ready to do a `make ping` in `ttn-multitech-cm`.

3. A merge request on the organization's inventory repository adds, for each gateway that needs it:

    - a `host_vars` file, with the tunnel ports from the jumphost UID and the description `<product id> <last three octets of the MAC> (inventory)`;
    - a line in `inventory/hosts`, in the group named by `--group`, or by default the organization's `default_groups` entry in `settings.json` for a gateway with or without a modem.

   A gateway in `[unprovisioned]` moves to that group. A gateway already in another group stays there, with a warning; existing `host_vars` are kept, but their `ssh_tunnel_remote_port` must match the jumphost UID. If every gateway is already recorded, no merge request is opened; if an earlier run's merge request for the same gateways is still open, the program reports it and opens no other.

4. Each gateway has a record on the jumphost (`gateway_state.json`, written by `seed-gateway-state.sh` from jumphost-gateway-tools), and the playbook has been applied to it, which also registers it on The Things Network. Both run from the merge request's branch. When they succeed, the program merges the merge request (when the org repo's pipeline passes), so the repository's master branch records every gateway that has been set up. If the apply fails, the merge request stays open. `--no-apply` stops before the playbook and merges the record.

## Logistics

### Set up this script with uv

This needs [uv](https://docs.astral.sh/uv/getting-started/installation/); uv fetches a suitable Python (3.11 or later) if the system doesn't have one.

On Linux or macOS, install uv with:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

The installer puts `uv` in `~/.local/bin` and adds that directory to `PATH` in your shell startup files. Open a new shell (or source the env file it names, usually `~/.local/bin/env`) before going on. The [installation page](https://docs.astral.sh/uv/getting-started/installation/) covers Windows and other methods.

Then set up the program:

```bash
git clone git@github.com:things-nyc/ttn_mass_provision
cd ttn_mass_provision

# create .venv and install the dependencies listed in uv.lock
uv sync

# make sure the script is functional
uv run ttn_mass_provision --help
```

`make venv` runs `uv sync`. `make build` puts a wheel and source archive in `dist`.

To install the program as a command outside this directory:

```bash
uv tool install git+https://github.com/things-nyc/ttn_mass_provision
```

## Running the program

### Setup

Once on each machine, and again whenever a run says to:

```bash
uv run ttn_mass_provision --setup
```

If the env file, `~/.config/ttn_mass_provision/env` (under `$XDG_CONFIG_HOME` if that is set; another file with `--env-file`), lacks `MLINUX_PASSWORD`, setup asks for the mLinux password twice, without echo, and saves it there with mode 600.

The `ttn-lw-cli` config file is the first of these that is set: `TTN_LW_CONFIG` in the environment, `TTN_LW_CONFIG` in the env file, or `ttn-lw-cli.yml` in the `--cm-dir` checkout. If `TTN_LW_CONFIG` is set in the environment, setup saves it, as an absolute path, in the env file, so later runs use it without the variable set. If the file doesn't exist, setup creates it with `ttn-lw-cli use` for the cluster you name (default `nam1`). The snap `ttn-lw-cli` can't read a file whose path has a name starting with a dot, so the checks report such a path.

Setup then logs `ttn-lw-cli` in (open the URL it prints, sign in, paste the code back) and `glab`, if they aren't, and makes the checks below. It can't load keys into the ssh agent; if the provisioning or operating key is missing, it says so, and you load it with `ssh-add` and run setup again. Setup asks only about what is missing, so it is safe to run at any time.

### Provisioning

In most cases, the following command will work:

```bash
uv run ttn_mass_provision -v
```

Before it changes anything, the program checks that the `ttn-lw-cli` config file exists and `ttn-lw-cli` is logged in with it, that Docker runs, that `glab` is logged in to the org repo's host, and (unless `--no-apply`) that the ssh agent holds a provisioning key and an operating key (read from a shallow clone of the org repo). If any check fails, it lists what to do and stops. `--noop` skips the checks.

Messages containing the string "ERROR:" indicate that something has gone wrong and that the program didn't work. If you can't figure out why you're getting an error, try adding the `--debug` option to the command line.

The program refuses the env file if group or others have any access to it. It takes the first password it finds: `--password`, then `MLINUX_PASSWORD` in the environment, then `MLINUX_PASSWORD` in the env file, then a prompt (without echo) when run from a terminal. The program passes the config file's absolute path as `TTN_LW_CONFIG` to `seed-gateway-state.sh` and `bin/run`. Avoid `--password`: shell history and `ps` show it, and the initial mLinux password is the same on every gateway.

### Reflashing an MTCDT

`--reflash` rewrites one MTCDT's kernel and root filesystem from U-Boot, over the board's serial console (the Exar USB port, 115200 8N1), with images served by a TFTP server on the board's network. It needs no password and doesn't provision; after it, provision the board with a normal run.

```bash
uv run ttn_mass_provision --reflash -v --serial /dev/ttyUSB1 \
    --tftp-root /srv/tftp-bench --tftp-server 192.168.4.200 --power-outlet 3
```

It downloads `ttni-base-image-mtcdt-upgrade.bin` from `--image-url` (default the TTN mLinux 5.3.31 MTCDT image) into `~/.cache/ttn_mass_provision`, checks it against `md5sums.txt`, and copies `uImage.bin` and `rootfs.jffs2` into `ttn_mass_provision/` under `--tftp-root`. It then power-cycles the board (with `--power-outlet N`, by running `--power-script off N` and `on N`; without it, it asks you to), stops autoboot, refuses a board whose banner doesn't say MTCDT, loads and writes the kernel (NAND 0x200000) and root filesystem (0x1800000), reads the root filesystem back and checks its CRC-32, erases the config partition (0x800000), saves U-Boot's environment, boots, and waits for a login prompt. `--boot-args` adds kernel arguments for that first boot only, without saving them (for example `--boot-args init=/sbin/init`, which makes the kernel say why init fails). Close any terminal program holding the serial port first. The console output goes to `reflash-<time>.log` beside the image (`--console-log` to change). `--noop` prints the U-Boot commands without touching the board.

It stops at the first unexpected answer from U-Boot, usually leaving the board at the U-Boot prompt. It doesn't rewrite the bootloaders (AT91Bootstrap and U-Boot), and doesn't handle the MTCAP.

## Important gotchas

1. If you activate `.venv` and run `python -m ttn_mass_provision` instead of `uv run`, use `python`, not `python3`. Some virtual environments replace `python` but not `python3`, so `python3` runs the system Python, which lacks the dependencies.

2. Watch out for tab completion when writing a `python -m` command. On many systems, if you use `<tab>` to complete `ttn_mass_provision`, you'll get a trailing `/`.  The command `python -m ttn_mass_provision/` typically does not work.

## Meta

### Git repo (for code and issues)

https://github.com/things-nyc/ttn_mass_provision

### Author

Terry Moore

### Status

2025-02-15: This tool works, but it's rough, especially when it comes to error handling.

### Future Directions

* See [Issues](https://github.com/things-nyc/ttn_mass_provision/issues) page on GitHub.

### Prerequisites

V0.9.0-pre3 was tested on macOS 14.6.1 arm64 (as reported by `sw_vers`) with python3 v3.12.4. It's also been tested on Debian with Python v3.11.

### License

Released under MIT license.

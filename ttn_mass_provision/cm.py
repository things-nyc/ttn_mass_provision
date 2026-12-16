##############################################################################
#
# Name: cm.py
#
# Function:
#       Cm() class: runs ttn-multitech-cm's container (bin/run) against
#       the clone of the org's inventory repository, to seed the gateway
#       records on the jumphost and to apply the playbook.
#
# Copyright notice and license:
#       See LICENSE.md
#
# Author:
#       Terry Moore
#
##############################################################################

#### imports ####
import logging
import os
import pathlib
import re
import subprocess

class Cm():
    class Error(Exception):
        """ this is the Exception thrown by class Cm """
        pass

    def __init__(self, cm_dir: pathlib.Path, tools_dir: pathlib.Path, org_dir: pathlib.Path, options,
                 env: dict[str, str] | None = None):
        self.cm_dir = cm_dir.resolve()
        self.tools_dir = tools_dir.resolve()
        self.org_dir = org_dir.resolve()
        self.options = options
        self.env = env or {}            # added to the environment of every command
        self.logger = logging.getLogger(__name__)
        if options.debug:
            self.logger.setLevel('DEBUG')
        elif options.verbose:
            self.logger.setLevel('INFO')
        else:
            self.logger.setLevel('WARNING')

    def check(self) -> None:
        """Raise Error unless the checkouts the later steps need are present."""
        if not (self.cm_dir / "bin" / "run").is_file():
            raise self.Error(f"no bin/run in {self.cm_dir}; use --cm-dir")
        if not (self.tools_dir / "seed-gateway-state.sh").is_file():
            raise self.Error(f"no seed-gateway-state.sh in {self.tools_dir}; use --tools-dir")

    # run a command, with its output going to ours; return the exit status.
    # stdin is /dev/null: bin/run's ttn-lw-cli check reads stdin when it
    # is a pipe, and would wait on ours.
    def _run(self, args: list[str], cwd: pathlib.Path, env: dict[str, str] | None = None) -> int:
        self.logger.info("run (in %s): %s", cwd, " ".join(args))
        full_env = os.environ | self.env | (env or {})
        return subprocess.run(args, cwd=cwd, env=full_env, stdin=subprocess.DEVNULL).returncode

    def seed(self, hostnames: list[str], jumphost: str) -> bool:
        """Write each gateway's record on the jumphost, replacing any.

        The records come from the inventory, which this run has just
        written, so an existing record is out of date.
        """
        patterns = ["^" + re.escape(h) + "$" for h in hostnames]
        status = self._run(
            [str(self.tools_dir / "seed-gateway-state.sh"),
             "-f", "-o", str(self.org_dir), "-C", str(self.cm_dir),
             "-H", jumphost, *patterns],
            cwd=self.cm_dir)
        if status != 0:
            self.logger.error("seed-gateway-state.sh failed: exit %d", status)
        return status == 0

    def apply(self, hostnames: list[str]) -> bool:
        """Run the playbook on the gateways, one bin/run at a time."""
        # the Makefile insists on a fact cache directory; the org repos
        # don't track it, so a fresh clone has none.
        (self.org_dir / "catalog").mkdir(exist_ok=True)
        status = self._run(
            ["bin/run", "make", "TARGET=" + ",".join(hostnames), "apply"],
            cwd=self.cm_dir,
            env={"TTN_ORG": str(self.org_dir)})
        if status != 0:
            self.logger.error("apply failed: exit %d", status)
        return status == 0

### end of file ###

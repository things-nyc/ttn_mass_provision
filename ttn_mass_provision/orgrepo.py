##############################################################################
#
# Name: orgrepo.py
#
# Function:
#       OrgRepo() class: records provisioned Conduits in the organization's
#       inventory repository (host_vars and the hosts file), and opens a
#       merge request with the change.
#
# Copyright notice and license:
#       See LICENSE.md
#
# Author:
#       Terry Moore
#
##############################################################################

#### imports ####
from dataclasses import dataclass
import hashlib
import logging
import pathlib
import re
import subprocess
import tempfile

#### the group that holds gateways with a jumphost login but no setup ####
UNPROVISIONED_GROUP = "unprovisioned"

##############################################################################
#
# Text helpers for the Ansible "hosts" file. These work on the text, not a
# parsed form, so that comments and layout survive.
#
##############################################################################

_GROUP_RE = re.compile(r"^\[([^\]]+)\]\s*$")

def _is_host_line(line: str) -> bool:
    s = line.strip()
    return s != "" and not s.startswith(("#", ";", "["))

def find_host(hosts_text: str, hostname: str) -> str | None:
    """Return the group that lists hostname, or None."""
    group = None
    for line in hosts_text.splitlines():
        m = _GROUP_RE.match(line)
        if m:
            group = m.group(1)
        elif _is_host_line(line) and line.split()[0] == hostname:
            return group
    return None

def host_line(hostname: str, description: str) -> str:
    return f"{hostname}\t#{description}"

def remove_host(hosts_text: str, hostname: str) -> str:
    """Remove hostname's line, wherever it is."""
    lines = hosts_text.split("\n")
    return "\n".join(
        l for l in lines
        if not (_is_host_line(l) and l.split()[0] == hostname)
        )

def add_host(hosts_text: str, group: str, line: str) -> str:
    """Add line after the last host line of group (or after its header).

    Comment lines after a group's last host belong to the next group, so
    the new line goes before them. Raises KeyError if the group has no
    header in the file.
    """
    lines = hosts_text.split("\n")
    header = None
    for i, l in enumerate(lines):
        m = _GROUP_RE.match(l)
        if m and m.group(1) == group:
            header = i
            break
    if header is None:
        raise KeyError(group)

    last = header
    for i in range(header + 1, len(lines)):
        if _GROUP_RE.match(lines[i]):
            break
        if _is_host_line(lines[i]):
            last = i
    lines.insert(last + 1, line)
    return "\n".join(lines)

_PORT_RE = re.compile(r"^ssh_tunnel_remote_port:\s*(\d+)", re.MULTILINE)

def hostvars_port(hostvars_text: str) -> int | None:
    m = _PORT_RE.search(hostvars_text)
    return int(m.group(1)) if m else None

##############################################################################
#
# What to record for one Conduit
#
##############################################################################

@dataclass
class GatewayRecord:
    hostname: str               # e.g. ttn-nyc-00-08-00-4a-f7-c9
    description: str            # e.g. mtcap-lna3-915-041a 4a-f7-c9 (inventory)
    group: str                  # the software group to put it in
    remote_port: int            # jumphost UID, also the tunnel port
    keepalive_port: int         # autossh -M port

##############################################################################
#
# The OrgRepo class
#
##############################################################################

class OrgRepo():
    BRANCH_PREFIX = "mass-provision/"

    class Error(Exception):
        """ this is the Exception thrown by class OrgRepo """
        pass

    def __init__(self, repo_url: str, hostvars_template: str, options, workdir: pathlib.Path | None = None):
        self.repo_url = repo_url
        self.template = hostvars_template
        self.options = options
        self.logger = logging.getLogger(__name__)
        if options.debug:
            self.logger.setLevel('DEBUG')
        elif options.verbose:
            self.logger.setLevel('INFO')
        else:
            self.logger.setLevel('WARNING')
        self._tempdir = None
        if workdir is None:
            self._tempdir = tempfile.TemporaryDirectory(prefix="ttn_mass_provision-")
            workdir = pathlib.Path(self._tempdir.name)
        # name the clone after the repository: seed-gateway-state.sh
        # records the org directory's name in each gateway's record.
        name = re.sub(r"\.git$", "", repo_url.rstrip("/").split("/")[-1].split(":")[-1])
        self.dir = workdir / name

    # run a command in the clone; raise on failure
    def _run(self, *args: str, cwd: pathlib.Path | None = None) -> str:
        cwd = self.dir if cwd is None else cwd
        self.logger.debug("run: %s", " ".join(args))
        result = subprocess.run(args, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True)
        if result.returncode != 0:
            raise self.Error(f"{' '.join(args)}: exit {result.returncode}: {result.stderr.strip()}")
        return result.stdout

    def clone(self) -> None:
        self.logger.info("clone %s", self.repo_url)
        self.dir.parent.mkdir(parents=True, exist_ok=True)
        self._run("git", "clone", "-q", self.repo_url, str(self.dir), cwd=self.dir.parent)

    def hostvars_path(self, hostname: str) -> pathlib.Path | None:
        for suffix in (".yml", ".yaml"):
            p = self.dir / "inventory" / "host_vars" / (hostname + suffix)
            if p.exists():
                return p
        return None

    def render_hostvars(self, gw: GatewayRecord) -> str:
        return self.template.format(
            hostname=gw.hostname,
            remote_port=gw.remote_port,
            keepalive_port=gw.keepalive_port,
            description=gw.description
            )

    def apply(self, gateways: list[GatewayRecord]) -> list[str]:
        """Change the clone's working tree for gateways.

        Returns the hostnames that changed. A gateway already in a
        group other than [unprovisioned] keeps its group (with a warning
        if that isn't the group asked for); one in [unprovisioned] moves
        to its group. Existing host_vars are kept, but their tunnel port
        must match the jumphost UID.
        """
        logger = self.logger
        hosts_path = self.dir / "inventory" / "hosts"
        hosts_text = hosts_path.read_text()
        changed: list[str] = []

        for gw in gateways:
            touched = False

            hv = self.hostvars_path(gw.hostname)
            if hv is None:
                hv = self.dir / "inventory" / "host_vars" / (gw.hostname + ".yml")
                hv.write_text(self.render_hostvars(gw))
                logger.info("%s: wrote %s", gw.hostname, hv.name)
                touched = True
            else:
                port = hostvars_port(hv.read_text())
                if port != gw.remote_port:
                    raise self.Error(
                        f"{gw.hostname}: {hv.name} has ssh_tunnel_remote_port {port}, "
                        f"but the jumphost UID is {gw.remote_port}"
                        )
                logger.info("%s: %s already present", gw.hostname, hv.name)

            current = find_host(hosts_text, gw.hostname)
            if current is None or current == UNPROVISIONED_GROUP:
                hosts_text = remove_host(hosts_text, gw.hostname)
                try:
                    hosts_text = add_host(hosts_text, gw.group, host_line(gw.hostname, gw.description))
                except KeyError:
                    raise self.Error(f"group [{gw.group}] not found in inventory/hosts")
                logger.info("%s: added to [%s]%s", gw.hostname, gw.group,
                            "" if current is None else f" from [{current}]")
                touched = True
            elif current != gw.group:
                logger.warning("%s: already in [%s], not [%s]; left as is",
                               gw.hostname, current, gw.group)
            else:
                logger.info("%s: already in [%s]", gw.hostname, gw.group)

            if touched:
                changed.append(gw.hostname)

        if changed:
            hosts_path.write_text(hosts_text)
        return changed

    def branch_name(self, hostnames: list[str]) -> str:
        digest = hashlib.sha1("\n".join(sorted(hostnames)).encode()).hexdigest()[:8]
        return self.BRANCH_PREFIX + digest

    def submit(self, hostnames: list[str]) -> str | None:
        """Commit, push and open a merge request; return its URL.

        If the branch is already on the remote, an earlier run made the
        same change and its merge request is still open: report it,
        don't make another, and check out that branch.
        """
        logger = self.logger
        branch = self.branch_name(hostnames)
        if self._run("git", "ls-remote", "--heads", "origin", branch).strip():
            listing = self._run("glab", "mr", "list", "--source-branch", branch).strip()
            logger.warning("branch %s is already on the remote; an earlier run opened its merge request:\n%s",
                           branch, listing)
            # work from that branch, so the seed and the apply see the
            # gateways; drop this run's copy of the same change.
            self._run("git", "checkout", "-q", "--", ".")
            self._run("git", "clean", "-q", "-f", "--", "inventory")
            self._run("git", "checkout", "-q", "-b", branch, "origin/" + branch)
            return None

        title = ("Add " + hostnames[0]) if len(hostnames) == 1 \
                    else f"Add {len(hostnames)} gateways"
        body = "Recorded by ttn_mass_provision:\n\n" + \
                    "\n".join(f"- {h}" for h in hostnames) + "\n"

        self._run("git", "checkout", "-q", "-b", branch)
        self._run("git", "add", "-A", "inventory")
        self._run("git", "commit", "-q", "-m", title, "-m", body)
        if self.options.noop:
            logger.warning("--noop: not pushing; the change is:\n%s",
                           self._run("git", "show", "--stat", "HEAD"))
            return None
        self._run("git", "push", "-q", "-u", "origin", branch)
        out = self._run("glab", "mr", "create", "--remove-source-branch", "--yes",
                        "--source-branch", branch,
                        "--title", title, "--description", body)
        urls = re.findall(r"https://\S+/merge_requests/\d+", out)
        return urls[-1] if urls else out.strip()

    def merge(self) -> bool:
        """Merge the merge request for the clone's branch, if there is one.

        glab sets auto-merge while the org repo's pipeline runs, so the
        merge happens when the pipeline passes. --sha makes sure what
        merges is what this run applied.
        """
        logger = self.logger
        branch = self._run("git", "branch", "--show-current").strip()
        if not branch.startswith(self.BRANCH_PREFIX):
            logger.info("nothing to merge: the gateways were already on %s", branch)
            return True
        if self.options.noop:
            logger.warning("--noop: not merging %s", branch)
            return True
        sha = self._run("git", "rev-parse", "HEAD").strip()
        try:
            out = self._run("glab", "mr", "merge", branch, "--yes", "--sha", sha,
                            "--remove-source-branch")
        except self.Error as e:
            logger.error("couldn't merge the merge request for %s; it stays open: %s", branch, e)
            return False
        logger.info("%s", out.strip())
        return True

### end of file ###

##############################################################################
#
# Name: test_orgrepo.py
#
# Function:
#       Tests for the inventory edits in orgrepo.py.
#
# Copyright notice and license:
#       See LICENSE.md
#
# Author:
#       Terry Moore
#
##############################################################################

import argparse
from importlib.resources import files as importlib_files
import pathlib

import pytest

from ttn_mass_provision.orgrepo import (
    GatewayRecord, OrgRepo, add_host, find_host, host_line, hostvars_port,
    remove_host,
    )

HOSTS = """\
[test]

[v3_production_osmlinux5_3_31_basic]
ttn-nyc-00-08-00-4a-0a-41\t#mtcdt-210l 4a-0a-41 (Fat Cat Fab Lab)

[v3_production_osmlinux5_3_31_basic_cell]
ttn-nyc-00-08-00-4a-84-98\t#mtcdt-l4n1 4a-84-98 (NYC 25-11 cell)
ttn-nyc-00-08-00-4b-04-64       #mtcdt-ln4l-247a 4b-04-64 (225 Central Park North)

# Gateways with a jumphost login that nobody has provisioned yet.
[unprovisioned]
ttn-nyc-00-08-00-4a-0f-8b\t#mtcdt 4a-0f-8b (inventory)

[empty]

[ssh_host]
jumphost
"""

def test_find_host():
    assert find_host(HOSTS, "ttn-nyc-00-08-00-4b-04-64") == "v3_production_osmlinux5_3_31_basic_cell"
    assert find_host(HOSTS, "ttn-nyc-00-08-00-4a-0f-8b") == "unprovisioned"
    assert find_host(HOSTS, "ttn-nyc-00-08-00-4a-f7-c9") is None
    # a name that appears only in a comment isn't a host
    assert find_host(HOSTS, "4a-0a-41") is None

def test_add_host_goes_before_next_groups_comments():
    line = host_line("ttn-nyc-00-08-00-4a-f7-c9", "mtcap 4a-f7-c9 (inventory)")
    out = add_host(HOSTS, "v3_production_osmlinux5_3_31_basic_cell", line).split("\n")
    i = out.index(line)
    assert out[i - 1].startswith("ttn-nyc-00-08-00-4b-04-64")
    assert out[i + 1] == ""
    assert out[i + 2].startswith("# Gateways with")

def test_add_host_empty_group():
    out = add_host(HOSTS, "empty", "h1\t#d").split("\n")
    assert out[out.index("[empty]") + 1] == "h1\t#d"

def test_add_host_unknown_group():
    with pytest.raises(KeyError):
        add_host(HOSTS, "nonesuch", "h1")

def test_remove_host():
    out = remove_host(HOSTS, "ttn-nyc-00-08-00-4a-0f-8b")
    assert find_host(out, "ttn-nyc-00-08-00-4a-0f-8b") is None
    assert out.count("\n") == HOSTS.count("\n") - 1

def test_hostvars_port():
    assert hostvars_port("x: 1\nssh_tunnel_remote_port: 20184\n") == 20184
    assert hostvars_port("x: 1\n") is None

##############################################################################
# OrgRepo.apply() against a directory laid out like an org repo
##############################################################################

TEMPLATE = importlib_files("ttn_mass_provision").joinpath("hostvars_template.yml").read_text()

@pytest.fixture
def repo(tmp_path: pathlib.Path) -> OrgRepo:
    options = argparse.Namespace(debug=False, verbose=False, noop=False)
    r = OrgRepo("unused", TEMPLATE, options, tmp_path)
    (r.dir / "inventory" / "host_vars").mkdir(parents=True)
    (r.dir / "inventory" / "hosts").write_text(HOSTS)
    return r

def gw(hostname: str, port: int, group="v3_production_osmlinux5_3_31_basic_cell") -> GatewayRecord:
    return GatewayRecord(
        hostname=hostname,
        description=f"mtcap-lna3-915-041a {hostname[-8:]} (inventory)",
        group=group,
        remote_port=port,
        keepalive_port=(port - 20000) * 2 + 40000,
        )

def hosts(r: OrgRepo) -> str:
    return (r.dir / "inventory" / "hosts").read_text()

def test_apply_new_gateway(repo: OrgRepo):
    g = gw("ttn-nyc-00-08-00-4a-f7-c9", 20254)
    assert repo.apply([g]) == [g.hostname]
    hv = (repo.dir / "inventory" / "host_vars" / (g.hostname + ".yml")).read_text()
    assert "hostname: ttn-nyc-00-08-00-4a-f7-c9\n" in hv
    assert "ssh_tunnel_remote_port: 20254\n" in hv
    assert "ssh_tunnel_keepalive_base_port: 40508\n" in hv
    assert 'ansible_port: "{{ ssh_tunnel_remote_port }}"' in hv
    assert "description: 'mtcap-lna3-915-041a 4a-f7-c9 (inventory)'" in hv
    assert find_host(hosts(repo), g.hostname) == g.group

def test_apply_is_idempotent(repo: OrgRepo):
    g = gw("ttn-nyc-00-08-00-4a-f7-c9", 20254)
    repo.apply([g])
    before = hosts(repo)
    assert repo.apply([g]) == []
    assert hosts(repo) == before

def test_apply_moves_from_unprovisioned_and_keeps_hostvars(repo: OrgRepo):
    name = "ttn-nyc-00-08-00-4a-0f-8b"
    hv = repo.dir / "inventory" / "host_vars" / (name + ".yml")
    hv.write_text("hostname: x\nssh_tunnel_remote_port: 20245\n")
    assert repo.apply([gw(name, 20245)]) == [name]
    assert find_host(hosts(repo), name) == "v3_production_osmlinux5_3_31_basic_cell"
    assert hv.read_text() == "hostname: x\nssh_tunnel_remote_port: 20245\n"

def test_apply_leaves_other_group(repo: OrgRepo):
    name = "ttn-nyc-00-08-00-4a-0a-41"
    (repo.dir / "inventory" / "host_vars" / (name + ".yaml")).write_text(
        "ssh_tunnel_remote_port: 20010\n")
    assert repo.apply([gw(name, 20010)]) == []
    assert find_host(hosts(repo), name) == "v3_production_osmlinux5_3_31_basic"

def test_apply_port_mismatch(repo: OrgRepo):
    name = "ttn-nyc-00-08-00-4a-0f-8b"
    (repo.dir / "inventory" / "host_vars" / (name + ".yml")).write_text(
        "ssh_tunnel_remote_port: 20999\n")
    with pytest.raises(OrgRepo.Error):
        repo.apply([gw(name, 20245)])

def test_apply_unknown_group(repo: OrgRepo):
    with pytest.raises(OrgRepo.Error):
        repo.apply([gw("ttn-nyc-00-08-00-4a-f7-c9", 20254, group="nonesuch")])

def test_branch_name_is_stable(repo: OrgRepo):
    assert repo.branch_name(["b", "a"]) == repo.branch_name(["a", "b"])
    assert repo.branch_name(["a"]) != repo.branch_name(["b"])

def test_rendered_hostvars_have_no_tabs(repo: OrgRepo):
    # YAML doesn't allow a tab before a comment; yamllint in the org
    # repos' CI rejects one.
    assert "\t" not in repo.render_hostvars(gw("ttn-nyc-00-08-00-4a-f7-c9", 20254))

def test_merge_skips_master(repo: OrgRepo, monkeypatch):
    ran = []
    def fake_run(*args, cwd=None):
        ran.append(args)
        return "master\n" if args[:2] == ("git", "branch") else ""
    monkeypatch.setattr(repo, "_run", fake_run)
    assert repo.merge()
    assert ran == [("git", "branch", "--show-current")]

def test_merge_uses_branch_and_sha(repo: OrgRepo, monkeypatch):
    ran = []
    def fake_run(*args, cwd=None):
        ran.append(args)
        if args[:2] == ("git", "branch"):
            return "mass-provision/0123abcd\n"
        if args[:2] == ("git", "rev-parse"):
            return "f00d\n"
        return "merged\n"
    monkeypatch.setattr(repo, "_run", fake_run)
    assert repo.merge()
    assert ran[-1] == ("glab", "mr", "merge", "mass-provision/0123abcd", "--yes",
                       "--sha", "f00d", "--remove-source-branch")

def test_clone_dir_is_named_after_the_repo(tmp_path: pathlib.Path):
    options = argparse.Namespace(debug=False, verbose=False, noop=False)
    r = OrgRepo("git@gitlab-x.mcci.com:client/milkweed/mcgraw/org-ttnnyc-gateways.git",
                TEMPLATE, options, tmp_path)
    assert r.dir == tmp_path / "org-ttnnyc-gateways"

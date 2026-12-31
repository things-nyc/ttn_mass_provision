##############################################################################
#
# Name: app.py
#
# Function:
#       Toplevel App() class
#
# Copyright notice and license:
#       See LICENSE.md
#
# Author:
#       Terry Moore
#
##############################################################################

#### imports ####
import argparse
import getpass
from importlib.resources import files as importlib_files
import invoke
import io
import ipaddress
import jsons
import logging
import os
import pathlib
import re
import sys
import time
import typing

Any = typing.Any
Union = typing.Union
List = typing.List

from .constants import Constants
from .__version__ import __version__
from .cm import Cm
from .conduit import Conduit
from .jumphost import Jumphost
from .orgrepo import GatewayRecord, OrgRepo
from .envfile import Error as EnvFileError, default_env_file, read_env_file
from .password import ENV_VAR as PASSWORD_ENV_VAR, find_password
from . import preflight
from .interview import run_setup
from . import reflash
from .settings import Settings


##############################################################################
#
# The application class
#
##############################################################################

class App():
    def __init__(self):
        # load the constants
        self.constants = Constants()

        # load the settings -- must be before parsing args
        self._load_settings()

        self._load_authorized_keys()
        self._load_ssh_tunnel()
        self._load_hostvars_template()

        # now parse the args
        self.organization : Settings.Organization | None = None
        options = self._parse_arguments()
        self.args = options

        # set up logging
        logging.basicConfig(format="%(levelname)s: %(module)s: %(message)s")
        logger = logging.getLogger(__name__)
        if options.debug:
            logger.setLevel('DEBUG')
        elif options.verbose:
            logger.setLevel('INFO')
        else:
            logger.setLevel('WARNING')

        self.logger = logger

        # remaining arg validation
        self._validateArgs()

        # verbose: report the version.
        logger.info("ttn_mass_provision v%s", __version__)

        self._initialize()
        logger.info("App is initialized")
        return

    # load the settings file during initialization.
    def _load_settings(self):
        # read the JSON settings file
        settings_file = importlib_files("ttn_mass_provision").joinpath("settings.json")
        if not settings_file.is_file():
            raise self.Error(f"Can't find setup JSON file: {settings_file}")

        settings_text = ""
        try:
            settings_text = settings_file.read_text()
        except:
            raise self.Error(f"Can't read: {settings_file}")

        settings_dict: dict = jsons.loads(settings_text)
        self.settings = settings_dict

    # load the authorized keys
    def _load_authorized_keys(self):
        # read the public keys file
        conduit_authorized_key_file = importlib_files("ttn_mass_provision").joinpath("conduit_authorized_keys.pub")
        if not conduit_authorized_key_file.is_file():
            raise self.Error(f"Can't find authorized keys file: {conduit_authorized_key_file}")
        try:
            conduit_authorized_key_text = conduit_authorized_key_file.read_text()
        except Exception as e:
            raise self.Error(f"Can't read: {conduit_authorized_key_text}: {e}")

        self.authorized_keys: list = [ x.strip() for x in conduit_authorized_key_text.splitlines() ]

    # load the ssh_tunnel script
    def _load_ssh_tunnel(self):
        # read the public keys file
        ssh_tunnel_file = importlib_files("ttn_mass_provision").joinpath("ssh_tunnel")
        if not ssh_tunnel_file.is_file():
            raise self.Error(f"Can't find ssh_tunnel file: {ssh_tunnel_file}")
        try:
            ssh_tunnel_text = ssh_tunnel_file.read_text()
        except Exception as e:
            raise self.Error(f"Can't read: {ssh_tunnel_text}: {e}")

        self.settings["ssh_tunnel_script"] = [ line.strip() for line in ssh_tunnel_text.splitlines() ]

    # load the template for host_vars files
    def _load_hostvars_template(self):
        template_file = importlib_files("ttn_mass_provision").joinpath("hostvars_template.yml")
        try:
            self.hostvars_template = template_file.read_text()
        except Exception as e:
            raise self.Error(f"Can't read: {template_file}: {e}")

    class Error(Exception):
        """ this is the Exception thrown by class App """
        pass

    ##########################################################################
    #
    # The second-phase initializer
    #
    ##########################################################################

    def _initialize(self):
        if len(self.jumphosts) != 1:
            self.logger.error(f"{len(self.jumphosts)=}; can never be zero and for now must be exactly 1")
            sys.exit(1)

        pass

    ##########################################################################
    #
    # The argument parser
    #
    ##########################################################################

    def _parse_arguments(self):
        parser = argparse.ArgumentParser(
            prog="ttn_mass_provision",
            description=
                """
                Initialize all mLinux Conduits on a network segment to connect
                to a jumphost.
                """
            )

        #	Debugging
        group = parser.add_argument_group("Debugging options")
        group.add_argument("-d", "--debug",
                        dest="debug", default=False,
                        action='store_true',
                        help="Print debugging messages.")
        group.add_argument("--nodebug",
                        dest="debug",
                        action='store_false',
                        help="Do not print debugging messages.")
        group.add_argument("-v", "--verbose",
                        dest="verbose", default=False,
                        action='store_true',
                        help="Print verbose messages.")
        group.add_argument("-n", "--noop", "--dry-run",
                        dest="noop", default=False,
                        action='store_true',
                        help="Don't make changes, just list what we are going to do.")
        parser.add_argument(
                        "--version",
                        action='version',
                        help="Print version and exit.",
                        version="%(prog)s v"+__version__
                        )

        #	Options
        group = parser.add_argument_group("Configuration options")
        group.add_argument("--setup",
                        dest="setup", default=False,
                        action='store_true',
                        help="""
                        Ask for the settings the env file lacks (the mLinux password,
                        the ttn-lw-cli config file), save them there, log ttn-lw-cli and
                        glab in if needed, and check everything a run needs; then exit.
                        """)
        group.add_argument("--username", "--user", "-U",
                        dest="username", default=Constants.DEFAULT_MLINUX_USERNAME,
                        help="Username to use to connect (default %(default)s).")
        group.add_argument("--password", "--pass", "-P",
                        dest="password", default=None,
                        help=f"""
                        Password to use to connect. Shell history and ps show a password given
                        here; instead, set {PASSWORD_ENV_VAR} in the environment or in the --env-file,
                        or leave it out and type it at the prompt.
                        """)
        group.add_argument("--env-file",
                        dest="env_file", default=default_env_file(), type=pathlib.Path,
                        help=f"File of KEY=VALUE lines to read {PASSWORD_ENV_VAR} and {preflight.TTN_LW_CONFIG_VAR} from; group and others must have no access to it (default %(default)s).")
        group.add_argument("--address", "-A",
                        dest="address", default=Constants.DEFAULT_IP_ADDRESS,
                        help="IP address of the network holding the Conduits, as IpV4 addr/bits (default %(default)s).")
        group.add_argument("--manual", "-M",
                        dest="manual_addresses",
                        help="Comma-separated list of addresses for target gateways. Defeats arp scan if given")
        group.add_argument("--skip-if-ssh-fails", "-S",
                        dest="skip_if_ssh_fails",
                        action='store_true',
                        help="skip any candidate gateway if not able to log in with SSH, rather than failing"
                        )

        group = parser.add_argument_group("Reflash options")
        group.add_argument("--reflash",
                        dest="reflash", default=False,
                        action='store_true',
                        help="""
                        Instead of provisioning, reflash one MTCDT's kernel and root filesystem
                        from U-Boot over its serial console, erase its config partition, and boot it.
                        Needs --serial, --tftp-root and --tftp-server.
                        """)
        group.add_argument("--serial",
                        dest="serial",
                        help="the board's serial console, e.g. /dev/ttyUSB1 (115200 8N1).")
        group.add_argument("--tftp-root",
                        dest="tftp_root", type=pathlib.Path,
                        help=f"directory the bench TFTP server serves; the images go in its {reflash.TFTP_SUBDIR}/ subdirectory.")
        group.add_argument("--tftp-server",
                        dest="tftp_server",
                        help="address of the TFTP server on the board's network, e.g. 192.168.4.200.")
        group.add_argument("--board-ip",
                        dest="board_ip",
                        help="address U-Boot uses (default host .250 on the --tftp-server /24).")
        group.add_argument("--image-url",
                        dest="image_url", default=reflash.DEFAULT_IMAGE_URL,
                        help=f"directory holding {reflash.UPGRADE_BIN} and md5sums.txt (default %(default)s).")
        group.add_argument("--power-outlet",
                        dest="power_outlet", type=int,
                        help="power switch outlet the board is on; without it, you are asked to power-cycle the board.")
        group.add_argument("--power-script",
                        dest="power_script", default="~/bin/np05b",
                        help="command that switches an outlet, run as SCRIPT off|on N (default %(default)s).")
        group.add_argument("--boot-args",
                        dest="boot_args", default="",
                        help="kernel arguments added to bootargs for the first boot only (not saved), e.g. init=/sbin/init.")
        group.add_argument("--console-log",
                        dest="console_log", type=pathlib.Path,
                        help="file for everything the console prints (default reflash-<time>.log in ~/.cache/ttn_mass_provision).")

        group = parser.add_argument_group("Provisioning options")
        group.add_argument("--organization",
                        dest="organization",
                        default=Constants.DEFAULT_ORG_NAME,
                        help="default organization name (default %(default)s).")
        group.add_argument("--group",
                        dest="group",
                        help="inventory group for the gateways (default: from settings.json, by whether the gateway has a modem).")
        group.add_argument("--workdir",
                        dest="workdir", type=pathlib.Path,
                        help="directory for the clone of the organization's inventory repository (default: a temporary directory, removed at exit).")
        group.add_argument("--cm-dir",
                        dest="cm_dir", type=pathlib.Path,
                        default=Constants.DEFAULT_MULTITECH_CM_PATH,
                        help="ttn-multitech-cm checkout to run bin/run from (default %(default)s).")
        group.add_argument("--tools-dir",
                        dest="tools_dir", type=pathlib.Path,
                        default=Constants.DEFAULT_JUMPHOST_TOOLS_PATH,
                        help="jumphost-gateway-tools checkout, for seed-gateway-state.sh (default %(default)s).")
        group.add_argument("--no-apply",
                        dest="apply", default=True,
                        action='store_false',
                        help="stop after seeding the jumphost records; don't run the playbook.")


        options = parser.parse_args()
        if options.debug:
            options.verbose = options.debug

        # the ttn-lw-cli config: TTN_LW_CONFIG from the environment, else
        # from the env file, else ttn-lw-cli.yml in the ttn-multitech-cm tree.
        try:
            saved = read_env_file(options.env_file)
        except EnvFileError as e:
            parser.error(str(e))
        options.ttn_lw_config = preflight.choose_ttn_lw_config(options.cm_dir, os.environ, saved)

        if options.setup:
            # the interview reads and writes the env file itself
            return options

        if options.reflash:
            # U-Boot needs no password
            missing = [name for name, value in (("--serial", options.serial),
                                                ("--tftp-root", options.tftp_root),
                                                ("--tftp-server", options.tftp_server)) if not value]
            if missing:
                parser.error("--reflash needs " + ", ".join(missing))
            return options

        try:
            options.password = find_password(options.password, options.env_file)
        except EnvFileError as e:
            parser.error(str(e))
        if options.password is None:
            parser.error(f"no password: use {PASSWORD_ENV_VAR} (in the environment or {options.env_file}), "
                         "run from a terminal to be prompted, or give --password")

        return options

    ##########################################################################
    #
    # The argument validator; called from __init__() after setting up logging.
    #
    ##########################################################################

    def _validateArgs(self):
        options = self.args
        logger = self.logger

        # validate args.
        try:
            options.address = ipaddress.IPv4Network(options.address)
        except Exception as error:
            print("not a valid network address: %s: %s" % (options.address, error))
            sys.exit(1)

        if options.organization in self.settings["organizations"]:
            org_data = {
                "id": options.organization,
                "gateway_group": options.organization + "-gateways"
                }
            org_data |= self.settings["organizations"][options.organization]
            try:
                self.organization = Settings.Organization(**org_data)
            except Exception as e:
                raise self.Error(
                    f"can't convert Organization() for organization {options.organization:s}: check settings.json: {e}")
        else:
            print("not a valid organization: %s" % options.organization)
            sys.exit(1)

        # now, get the jumphosts
        jumphosts : list[Jumphost] = []
        for jumphost_tag in self.organization.jumphosts:
            if not jumphost_tag in self.settings["jumphosts"]:
                raise self.Error(
                    f"unknown jumphost tag {jumphost_tag} in organization {options.organization}, check settings.json"
                    )
            jumphost_data = {
                "hostname": jumphost_tag,
                "username": getpass.getuser(),
                "port": 22,
                "first_uid": Constants.JUMPHOST_FIRST_UID,
                "first_keepalive": Constants.JUMPHOST_FIRST_KEEPALIVE
                }
            jumphost_data |= self.settings["jumphosts"][jumphost_tag]
            try:
                jumphost_attr = Settings.JumphostAttributes(**jumphost_data)
            except Exception as e:
                raise self.Error(
                    f"can't convert jumphost data: org {options.organization:s}, jumphost {jumphost_tag}, data: {jumphost_data}, error: {e}"
                    )
            jumphost = Jumphost(jumphost_attr, options, self.settings)
            logger.debug("jumphost[%d]: %s", len(jumphosts), jumphost)
            jumphosts.append(jumphost)

        self.jumphosts = jumphosts
        return options

    #################
    # Test jumposts #
    #################
    def check_jumphosts(self) -> bool:
        logger = self.logger

        logger.debug("check_jumphosts")
        result = True
        for jumphost in self.jumphosts:
            if not jumphost.isreachable():
                logger.error("can't reach jumphost %s", jumphost.hostname)
                result = False
            else:
                logger.info("jumphost %s: ok", jumphost.hostname)

        logger.debug("check_jumphosts -> %s", result)
        return result

    #####################################################################
    # Find all the MultiTech gateways on the network using ping and arp #
    #####################################################################
    def _find_conduits_using_arp(self) -> bool:
        ARP_RE = re.compile(r'\S+ \((?P<ip>[0-9.]+)\) at (?P<macaddr>0?0:0?8:0?0(:[0-9a-fA-F]?[0-9a-fA-F]){3})\s')
        options = self.args
        logger = self.logger

        stdout = io.StringIO()

        hosts = ' '.join([ str(host) for host in options.address.hosts()])
        cmd = "for i in %s; do { ( ping -c2 -W1 $i 2>&1 | grep -q '0 received' || echo $i ; ) & disown; } done" % hosts
        try:
            logger.debug("launch command: %s", cmd)
            result = invoke.run(cmd, out_stream=stdout)
        except Exception as error:
            logger.error("mass ping failed: %s", error)
            return False

        # grab the arp table
        cmd = "arp -an"
        try:
            logger.debug("Running %s", cmd)
            result = invoke.run(cmd, out_stream=stdout)
        except Exception as error:
            logger.error("%s failed: %s", cmd, error)
            return False

        conduits: List[Conduit] = []
        macaddrs = dict()
        for line in result.stdout.split('\n'):
            match = ARP_RE.match(line)
            if not match:
                continue
            macaddr = '-'.join(["%02x" % int(hex, 16) for hex in match.group('macaddr').split(':')])
            if macaddr in macaddrs:
                logger.info("duplicate macaddr: %s", macaddr)
            else:
                conduits.append(
                    Conduit(
                        ip=ipaddress.IPv4Address(match.group('ip')),
                        mac=macaddr,
                        options=options,
                        settings=self.settings
                    )
                )
                macaddrs[macaddr] = True
        self.conduits = conduits
        self.conduits.sort(key=lambda conduit: conduit.mac)
        return True

    #
    # find conduits given a list of IPv4 addresses
    #
    def _find_conduits_using_addresses(self, addresses: List[str]) -> bool:
        options = self.args
        logger = self.logger
        logger.debug("_find_conduits_using_addresses: %s", str(addresses))
        conduits: List[Conduit] = []
        for address in addresses:
            conduits.append(
                Conduit(
                    ip=ipaddress.IPv4Address(address),
                    mac=None,
                    options=options,
                    settings=self.settings
                    )
                )
        self.conduits = conduits
        return len(conduits) > 0

    #
    # find conduits
    #
    def find_conduits(self) -> bool:
        options = self.args
        if options.manual_addresses == None:
            return self._find_conduits_using_arp()
        else:
            addresses = options.manual_addresses.split(',')
            return self._find_conduits_using_addresses(addresses)

    #################################################
    # Make sure all the Conduits have mac addresses #
    #################################################
    def get_mac_addresses(self) -> bool:
        result : bool = True
        for conduit in self.conduits:
            if not conduit.is_mac_known():
                if not conduit.get_mac_address():
                    result = False
        if result:
            self.conduits.sort(key=lambda conduit: conduit.mac)

        return result

    ##################################
    # Populate the Conduit type info #
    ##################################
    def get_product_ids(self) -> bool:
        result: bool = True
        for conduit in self.conduits:
            self.logger.info("%s: attributes %s", conduit.mac, conduit.product_attributes)
            if conduit.get_product_id():
                conduit.set_product_attributes()
            else:
                result = False
        return result

    ##############################
    # Populate the gateway names #
    ##############################
    def populate_gateway_names(self) -> bool:
        result: bool = True
        for conduit in self.conduits:
            result = conduit.generate_hostname(self.organization.prefix) and result
            result = conduit.generate_friendly_name(self.organization) and result
        return result

    #####################
    # Get the host keys #
    #####################
    def get_host_keys(self) -> bool:
        result : bool = True
        for conduit in self.conduits:
            if not conduit.fetch_gateway_public_key():
                self.logger.error("Can't get host key for %s. This shouldn't happen; it probably means that the gateway operating system is corrupt, or that you don't have an ssh agent running.", conduit.mac)
                result = False
        return result

    ##########################
    # Get the lorawan GW ids #
    ##########################
    def get_lora_eui64(self) -> bool:
        result : bool = True
        for conduit in self.conduits:
            if not conduit.fetch_lora_eui64():
                self.logger.error("Can't get LoRa EUI64 for %s. Usually this means the LoRa card is missing or not working.", conduit.mac)
                result = False
        return result

    #############################################
    # Create the gateway group on each jumphost #
    #############################################
    def create_gateway_groups_on_jumphosts(self) -> bool:
        result = True
        logger = self.logger
        organization = self.organization
        gateway_group = organization.gateway_group
        for jumphost in self.jumphosts:
            logger.info("%s: confirm gateway_group %s", jumphost.hostname, gateway_group)
            if not jumphost.create_gateway_group(gateway_group):
                result = False
                logger.error("Failed to create group %s for organization %s on jumphost %s. Check that you have an ssh agent running, and that you cah ssh to the jumphost and sudo to become root.",
                             gateway_group, organization.id, jumphost.hostname
                             )
        return result

    #############################################
    # Create the gateway users on each jumphost #
    #############################################
    def create_gateway_users_on_jumphosts(self) -> bool:
        result = True
        logger = self.logger
        organization = self.organization
        gateway_group = organization.gateway_group

        #
        # we don't want to handle multiple user ids on multi jumphosts: no way to test.
        # so the below code
        for conduit in self.conduits:
            for jumphost in self.jumphosts:
                username = conduit.hostname
                userid = conduit.get_jumphost_userid(jumphost)
                logger.info("%s: create gateway user %s group %s%s",
                            jumphost.hostname, username, gateway_group,
                            f" with user id {userid}" if userid != None else ""
                            )
                current_uid = jumphost.create_jumphost_user(desired_uid=userid, gateway_id=username, gateway_name=username, gateway_groupname=gateway_group)
                if current_uid == None:
                    result = False
                    logger.error("failed to create user %s (uid %s) for gateway %s on jumphost %s. Check that you have an ssh agent running, and that you cah ssh to the jumphost and sudo to become root.",
                                 username,
                                 "auto" if userid == None else str(userid),
                                 conduit.mac, jumphost.hostname
                                 )
                else:
                    conduit.set_jumphost_userid(jumphost, userid=current_uid)

                # if we successfully got this far, confirm ssh
                if result:
                    userid = conduit.get_jumphost_reverse_socket(jumphost)

                    if not jumphost.add_gateway_user_ssh_authorization(
                        keys=[ conduit.public_key ],
                        username=username,
                        gateway_group=gateway_group
                        ):
                        logger.error("%s: %s: failed to create ssh entries for user %s. Check that you have an ssh agent running, and that you cah ssh to the jumphost and sudo to become root.", conduit.mac, jumphost.hostname, username)
                        result = False

        return result

    # set up the jumphost tunnels on each gateway
    def setup_jumphost_tunnels_on_gateways(self) -> bool:
        # we know that there is exactly one jumphost, but we
        # code for multiple here and block it above.
        logger = self.logger
        result = True
        for conduit in self.conduits:
            for jumphost in self.jumphosts:
                if not conduit.setup_jumphost_tunnel(jumphost, authorized_keys=self.authorized_keys):
                    result = False
                    logger.error("%s: %s: failed to set up tunnel", conduit.mac, jumphost.hostname)

        return result

    ##################################################
    # Record the gateways in the organization's repo #
    ##################################################
    def record_in_org_repo(self) -> bool:
        logger = self.logger
        options = self.args
        jumphost = self.jumphosts[0]
        records: list[GatewayRecord] = []
        for conduit in self.conduits:
            if options.group is not None:
                group = options.group
            else:
                kind = "cellular" if conduit.product_attributes.has_cellular else "ethernet"
                group = self.organization.default_groups[kind]
            records.append(GatewayRecord(
                hostname=conduit.hostname,
                description=conduit.friendly_name,
                group=group,
                remote_port=conduit.get_jumphost_reverse_socket(jumphost),
                keepalive_port=conduit.get_jumphost_keepalive(jumphost)
                ))

        repo = OrgRepo(self.organization.repo_url, self.hostvars_template, options, options.workdir)
        self.org_repo = repo
        try:
            repo.clone()
            changed = repo.apply(records)
            if not changed:
                logger.info("the organization's repo already records every gateway")
                return True
            url = repo.submit(changed)
        except OrgRepo.Error as e:
            logger.error("%s", e)
            return False
        if url:
            print(f"merge request for {len(changed)} gateway(s): {url}")
        return True

    # the environment Cm adds for bin/run and seed-gateway-state.sh:
    # TTN_LW_CONFIG naming the config this run uses, so it needn't be
    # set in the shell.
    def cm_env(self) -> dict[str, str]:
        return {preflight.TTN_LW_CONFIG_VAR: str(self.args.ttn_lw_config)}

    ##################################################################
    # Seed the jumphost records and run the playbook on the gateways #
    ##################################################################
    def seed_and_apply(self) -> bool:
        logger = self.logger
        options = self.args
        hostnames = [conduit.hostname for conduit in self.conduits]
        if options.noop:
            logger.warning("--noop: not seeding or applying %s", ", ".join(hostnames))
            return True
        cm = Cm(options.cm_dir, options.tools_dir, self.org_repo.dir, options, env=self.cm_env())
        if not cm.seed(hostnames, self.jumphosts[0].hostname):
            return False
        if not options.apply:
            logger.info("--no-apply: not running the playbook")
        elif not cm.apply(hostnames):
            logger.error("the merge request stays open, since the apply failed")
            return False
        # the org repo is the record of the gateways; once they're set
        # up, put them on master.
        return self.org_repo.merge()

    #################################
    # Run the app and return status #
    #################################
    def run_reflash(self) -> int:
        options = self.args
        logger = self.logger
        cache = pathlib.Path.home() / ".cache" / "ttn_mass_provision"

        try:
            image = reflash.fetch_image(options.image_url,
                                        cache / re.sub(r"[^\w.-]+", "_", options.image_url),
                                        logger)
        except reflash.Error as e:
            logger.error("%s", e)
            return 1
        sizes = {"uimage": image.uimage.stat().st_size, "rootfs": image.rootfs.stat().st_size}
        board_ip = options.board_ip or reflash.default_board_ip(options.tftp_server)

        if options.noop:
            names = {"uimage": f"{reflash.TFTP_SUBDIR}/{image.uimage.name}",
                     "rootfs": f"{reflash.TFTP_SUBDIR}/{image.rootfs.name}"}
            logger.info("--noop: would stage %s and %s under %s, then send:",
                        image.uimage.name, image.rootfs.name, options.tftp_root)
            r = reflash.Reflasher(None, logger, noop=True)
            r.flash(names, sizes, board_ip, options.tftp_server, rootfs_crc=0)
            r.boot(options.boot_args)
            return 0

        try:
            import serial
            names = reflash.stage_image(image, options.tftp_root)
            log_path = options.console_log or cache / time.strftime("reflash-%Y%m%d-%H%M%S.log")
            log_path.parent.mkdir(parents=True, exist_ok=True)
            logger.info("console log: %s", log_path)
            with serial.Serial(options.serial, 115200, timeout=0.2) as port, open(log_path, "ab") as log:
                r = reflash.Reflasher(reflash.Console(port, log, logger), logger)
                if options.power_outlet is not None:
                    reflash.power_cycle(options.power_script, options.power_outlet, logger)
                else:
                    print("Power-cycle the board now.", file=sys.stderr)
                board = r.power_on_to_prompt()
                logger.info("board: product-id %s, mac %s, hw-version %s",
                            board.product_id, board.mac, board.hw_version)
                r.flash(names, sizes, board_ip, options.tftp_server,
                        rootfs_crc=reflash.padded_crc32(image.rootfs))
                version = r.boot(options.boot_args)
                logger.info("%s booted%s; provision it with a normal run",
                            board.mac, f" mLinux {version}" if version else "")
        except reflash.Error as e:
            logger.error("%s", e)
            logger.error("stopped; the board is where the console log ends (usually the U-Boot prompt)")
            return 1
        except OSError as e:
            logger.error("%s", e)
            return 1
        return 0

    def run(self) -> int:
        options = self.args
        logger = self.logger

        if options.reflash:
            return self.run_reflash()

        if options.setup or not options.noop:
            try:
                Cm(options.cm_dir, options.tools_dir, pathlib.Path("."), options).check()
            except Cm.Error as e:
                logger.error("%s", e)
                return 1

        if options.setup:
            return run_setup(options.env_file, options.ttn_lw_config,
                             os.environ.get(preflight.TTN_LW_CONFIG_VAR),
                             self.organization.repo_url, self.authorized_keys)

        if not options.noop:

            # check what the later steps need before changing anything
            problems = preflight.run_checks(options.ttn_lw_config, self.organization.repo_url,
                                            self.authorized_keys, apply=options.apply)
            for problem in problems:
                logger.error("%s", problem)
            if problems:
                return 1

        if not self.check_jumphosts():
            logger.error("not all jumphosts available. Check that you have an ssh agent running, and that you cah ssh to the jumphost and sudo to become root.")
            return 1

        if not self.find_conduits():
            logger.error("couldn't find any conduits")
            return 1

        logger.info("found %d conduits: %s", len(self.conduits), [ str(x) for x in self.conduits ])

        no_ssh: List[str] = []
        good_ssh: List[Conduit] = []

        for conduit in self.conduits:
            logger.info("check ssh for %s", str(conduit.ip))
            if not conduit.check_ssh_enabled():
                no_ssh.append(f"{conduit.mac}({str(conduit.ip)})")
            else:
                good_ssh.append(conduit)

        if len(no_ssh) > 0:
            if not options.skip_if_ssh_fails:
                logger.error("%d Conduits could not be reached: %s", len(no_ssh), ', '.join(no_ssh))
                return 1
            elif len(good_ssh) == 0:
                logger.error("No Conduits could be reached; failing: %s",
                            ', '.join(no_ssh)
                             )
                return 1
            else:
                logger.info("%d Conduits could not be reached, skipping: %s",
                            len(no_ssh),
                            ', '.join(no_ssh)
                           )
                self.conduits = good_ssh
        else:
            logger.info("all %d Conduits were reachable", len(self.conduits))

        # make sure all the mac addresses are set
        if not self.get_mac_addresses():
            logger.error("get_mac_addresses() failed")
            return 1

        # get all the product IDs for the Conduits
        if not self.get_product_ids():
            logger.error("get_product_ids() failed")
            return 1

        # populate the gateway names and descriptions
        if not self.populate_gateway_names():
            logger.error("populate_gateway_names failed")
            return 1

        # populate the host keys
        if not self.get_host_keys():
            logger.error("get_host_keys() failed")
            return 1

        # populate the lora EUI64
        if not self.get_lora_eui64():
            logger.error("get_lora_eui64() failed")
            return 1

        # create the jumphost gateway groups
        if not self.create_gateway_groups_on_jumphosts():
            logger.error("create_gateway_groups_on_jumphosts() failed")
            return 1

        # create users for each of the gateways in each of the jumphots
        if not self.create_gateway_users_on_jumphosts():
            logger.error("create_gateway_users_on_jumphosts() failed")
            return 1

        # setup the tunnels for each of the gateways
        if not self.setup_jumphost_tunnels_on_gateways():
            logger.error("setup_jumphost_tunnels_on_gateways failed")
            return 1

        # write host_vars and hosts in the org repo, and open an MR
        if not self.record_in_org_repo():
            logger.error("record_in_org_repo failed")
            return 1

        # seed the jumphost records and apply, from the clone
        if not self.seed_and_apply():
            logger.error("seed_and_apply failed")
            return 1

        logger.info("all done")
        return 0

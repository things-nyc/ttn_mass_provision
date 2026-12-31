##############################################################################
#
# Name: reflash.py
#
# Function:
#       Reflash an MTCDT Conduit's kernel and root filesystem from U-Boot,
#       over its serial console, with images served by TFTP.
#
# Copyright notice and license:
#       See LICENSE.md
#
# Author:
#       Terry Moore
#
##############################################################################

#### imports ####
import dataclasses
import hashlib
import ipaddress
import logging
import pathlib
import re
import shutil
import subprocess
import tarfile
import time
import typing
import urllib.request
import zlib

#### constants ####

# The MTCDT NAND layout, from the mLinux 5.3.31 kernel's partition
# table. That table splits the space after 0x9800000 into a separate
# "User data" partition, which the tool leaves alone.
UIMAGE_OFFSET = 0x200000
UIMAGE_SIZE = 0x600000
CONFIG_OFFSET = 0x800000
CONFIG_SIZE = 0x800000
ROOTFS_OFFSET = 0x1800000
ROOTFS_SIZE = 0x8000000

NAND_PAGE = 0x800
LOAD_ADDRESS = 0x22000000
RAM_END = 0x30000000            # 256 MiB from 0x20000000

UPGRADE_BIN = "ttni-base-image-mtcdt-upgrade.bin"
DEFAULT_IMAGE_URL = "https://ttni.tech/mlinux/images/mtcdt/5.3.31"

# Files in the upgrade image; nothing else is extracted.
UIMAGE = "uImage.bin"
ROOTFS = "rootfs.jffs2"
IMAGE_MEMBERS = {UIMAGE, UIMAGE + ".md5", ROOTFS, ROOTFS + ".md5", "model"}

# Where the images go under the TFTP root.
TFTP_SUBDIR = "ttn_mass_provision"

PROMPT = rb"U-Boot> "

class Error(Exception):
    """A reflash step failed; the message says which and why."""
    pass

##############################################################################
#
# The image
#
##############################################################################

@dataclasses.dataclass
class Image:
    uimage: pathlib.Path
    rootfs: pathlib.Path

def _md5(path: pathlib.Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def _expected_md5(text: str, name: str) -> str | None:
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[-1].lstrip("*") == name and re.fullmatch(r"[0-9a-f]{32}", fields[0]):
            return fields[0]
    return None

def fetch_image(url: str, cache: pathlib.Path, logger: logging.Logger) -> Image:
    """
    Download the upgrade image from url (unless the copy in cache
    already matches md5sums.txt), check it, and extract the kernel and
    root filesystem into cache. Returns their paths.
    """
    url = url.rstrip("/")
    cache.mkdir(parents=True, exist_ok=True)

    try:
        with urllib.request.urlopen(url + "/md5sums.txt", timeout=60) as r:
            sums = r.read().decode("utf-8", "replace")
    except Exception as e:
        raise Error(f"can't read {url}/md5sums.txt: {e}")
    expected = _expected_md5(sums, UPGRADE_BIN)
    if expected is None:
        raise Error(f"{url}/md5sums.txt has no line for {UPGRADE_BIN}")

    binpath = cache / UPGRADE_BIN
    if binpath.exists() and _md5(binpath) == expected:
        logger.info("using %s, already downloaded", binpath)
    else:
        logger.info("downloading %s/%s", url, UPGRADE_BIN)
        tmp = binpath.with_suffix(".part")
        try:
            with urllib.request.urlopen(url + "/" + UPGRADE_BIN, timeout=60) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f, 1 << 20)
        except Exception as e:
            raise Error(f"can't download {url}/{UPGRADE_BIN}: {e}")
        if _md5(tmp) != expected:
            tmp.unlink()
            raise Error(f"{UPGRADE_BIN}: md5 doesn't match {url}/md5sums.txt")
        tmp.replace(binpath)

    outdir = cache / "extract"
    if outdir.exists():
        shutil.rmtree(outdir)
    outdir.mkdir()
    try:
        with tarfile.open(binpath) as tar:
            members = tar.getmembers()
            names = {m.name for m in members}
            if names - IMAGE_MEMBERS or not {UIMAGE, ROOTFS, "model"} <= names:
                raise Error(f"{UPGRADE_BIN}: unexpected contents {sorted(names)}")
            for m in members:
                if not m.isfile():
                    raise Error(f"{UPGRADE_BIN}: {m.name} is not a plain file")
                with tar.extractfile(m) as src, open(outdir / m.name, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
    except tarfile.TarError as e:
        raise Error(f"{UPGRADE_BIN}: not a tar file: {e}")

    model = (outdir / "model").read_text(errors="replace").strip()
    if "mtcdt" not in model.lower():
        raise Error(f"{UPGRADE_BIN}: model is {model!r}, not mtcdt")

    for name in (UIMAGE, ROOTFS):
        sumfile = outdir / (name + ".md5")
        if sumfile.exists():
            want = sumfile.read_text().split()[0]
            if _md5(outdir / name) != want:
                raise Error(f"{name}: md5 doesn't match {name}.md5")

    image = Image(uimage=outdir / UIMAGE, rootfs=outdir / ROOTFS)
    if image.uimage.stat().st_size > UIMAGE_SIZE:
        raise Error(f"{UIMAGE} is larger than the kernel partition")
    if image.rootfs.stat().st_size > ROOTFS_SIZE:
        raise Error(f"{ROOTFS} is larger than the root partition")
    if LOAD_ADDRESS + _round_up(image.rootfs.stat().st_size, NAND_PAGE) > RAM_END:
        raise Error(f"{ROOTFS} doesn't fit in RAM above {LOAD_ADDRESS:#x}")
    return image

def stage_image(image: Image, tftp_root: pathlib.Path) -> dict[str, str]:
    """
    Copy the kernel and root filesystem under tftp_root. Returns the
    names U-Boot asks the TFTP server for.
    """
    dest = tftp_root / TFTP_SUBDIR
    dest.mkdir(parents=True, exist_ok=True)
    names = {}
    for key, path in (("uimage", image.uimage), ("rootfs", image.rootfs)):
        shutil.copyfile(path, dest / path.name)
        (dest / path.name).chmod(0o644)
        names[key] = TFTP_SUBDIR + "/" + path.name
    return names

def padded_crc32(path: pathlib.Path) -> int:
    """CRC-32 of path padded with 0xff to a whole NAND page, as U-Boot's crc32 reports it."""
    crc = 0
    size = 0
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            crc = zlib.crc32(chunk, crc)
            size += len(chunk)
    return zlib.crc32(b"\xff" * (_round_up(size, NAND_PAGE) - size), crc)

def _round_up(n: int, to: int) -> int:
    return (n + to - 1) // to * to

##############################################################################
#
# The console
#
##############################################################################

class Console:
    """
    The board's serial console: send lines, and wait for patterns.
    Everything read is appended to log.
    """
    def __init__(self, port, log: typing.BinaryIO, logger: logging.Logger, clock=time.monotonic):
        self.port = port
        self.log = log
        self.logger = logger
        self.clock = clock
        self.buffer = b""

    def _read(self) -> bytes:
        data = self.port.read(4096)
        if data:
            self.log.write(data)
            self.log.flush()
            self.buffer += data
        return data

    def drain(self, quiet: float = 0.5, limit: float = 5.0):
        """Read until nothing arrives for quiet seconds, then forget it."""
        deadline = self.clock() + limit
        last = self.clock()
        while self.clock() - last < quiet and self.clock() < deadline:
            if self._read():
                last = self.clock()
        self.buffer = b""

    def send(self, data: bytes):
        self.port.write(data)
        self.port.flush()

    def expect(self, patterns: list[bytes], timeout: float, poke: bytes | None = None) -> tuple[int, re.Match]:
        """
        Read until one of patterns matches the text read since the last
        match. Returns (index of pattern, match); the buffer keeps what
        follows the match. With poke, send it after every read, to stop
        autoboot.
        """
        compiled = [re.compile(p) for p in patterns]
        deadline = self.clock() + timeout
        while True:
            found = None
            for i, c in enumerate(compiled):
                m = c.search(self.buffer)
                if m and (found is None or m.start() < found[1].start()):
                    found = (i, m)
            if found:
                self.buffer = self.buffer[found[1].end():]
                return found
            if self.clock() > deadline:
                tail = self.buffer[-200:].decode("ascii", "replace")
                raise Error(f"timed out after {timeout:.0f} s waiting for {[p.decode() for p in patterns]}; last output: {tail!r}")
            self._read()
            if poke is not None:
                self.send(poke)

##############################################################################
#
# The reflash
#
##############################################################################

@dataclasses.dataclass
class Board:
    product_id: str = ""
    mac: str = ""
    hw_version: str = ""

class Reflasher:
    """Drives U-Boot through the reflash, one command at a time."""

    # timeouts, seconds
    BOOT_TIMEOUT = 120
    COMMAND_TIMEOUT = 30
    TFTP_TIMEOUT = 900
    ERASE_TIMEOUT = 300
    WRITE_TIMEOUT = 900
    LOGIN_TIMEOUT = 600

    def __init__(self, console: Console, logger: logging.Logger, noop: bool = False):
        self.console = console
        self.logger = logger
        self.noop = noop
        self.board = Board()

    def _parse_banner(self, text: bytes):
        for key, attr in ((rb"product-id:\s*(\S+)", "product_id"),
                          (rb"mac-addr:\s*(\S+)", "mac"),
                          (rb"hw-version:\s*(\S+)", "hw_version")):
            m = re.search(key, text)
            if m:
                setattr(self.board, attr, m.group(1).decode("ascii", "replace"))

    def power_on_to_prompt(self) -> Board:
        """Wait for the banner, read the board identity, and stop at the prompt."""
        c = self.console
        _, m = c.expect([rb"U-Boot 20\d\d"], self.BOOT_TIMEOUT)
        # With bootdelay 0, U-Boot checks once for a key, just after
        # "Hit any key"; the AT91 debug UART holds one character, so keep
        # sending Ctrl-C from the banner on.
        idx, m = c.expect([rb"Hit any key to stop autoboot", PROMPT], self.BOOT_TIMEOUT, poke=b"\x03")
        # c.buffer was trimmed at the match; the banner text is in the
        # match's string up to the match.
        self._parse_banner(m.string[:m.start()])
        if idx == 0:
            # Ctrl-C stops autoboot, and at the prompt clears the line.
            c.expect([PROMPT], self.COMMAND_TIMEOUT, poke=b"\x03")
        # Extra Ctrl-Cs print extra prompts; forget them.
        c.drain()
        return self.board

    def command(self, line: str, timeout: float | None = None, ok: bytes | None = None, fail: list[bytes] = ()) -> bytes:
        """
        Send one command and wait for the next prompt. With ok, the
        output must match it; any of fail ends the reflash.
        """
        if timeout is None:
            timeout = self.COMMAND_TIMEOUT
        self.logger.info("U-Boot> %s", line)
        if self.noop:
            return b""
        c = self.console
        c.send(line.encode("ascii") + b"\r")
        # A failure pattern may come long before the prompt (TFTP retries
        # forever), so watch for both.
        idx, m = c.expect([PROMPT, *fail], timeout)
        output = m.string[:m.end()] if idx else m.string[:m.start()]
        if idx:
            c.send(b"\x03")
            raise Error(f"{line!r} failed: {output.decode('ascii', 'replace').strip()[-300:]}")
        if ok is not None and not re.search(ok, output):
            raise Error(f"{line!r}: unexpected output: {output.decode('ascii', 'replace').strip()}")
        return output

    def load(self, name: str, size: int):
        """Load name by TFTP, check its size, and fill the rest of its last NAND page with 0xff.

        Only the tail is filled: a fill of the whole image takes long enough
        for the AT91 watchdog to reset the board, since U-Boot doesn't
        service the watchdog during mw.b.
        """
        padded = _round_up(size, NAND_PAGE)
        out = self.command(f"tftp {LOAD_ADDRESS:#x} {name}", timeout=self.TFTP_TIMEOUT,
                           fail=[rb"Retry count exceeded", rb"[Nn]ot [Ff]ound", rb"[Ee]rror", rb"ERROR", rb"Abort"])
        if not self.noop:
            m = re.search(rb"Bytes transferred = (\d+)", out)
            if not m:
                raise Error(f"tftp {name}: no transfer count in output: {out.decode('ascii', 'replace').strip()}")
            got = int(m.group(1))
            if got != size:
                raise Error(f"tftp {name}: got {got} bytes, expected {size}")
        if padded > size:
            self.command(f"mw.b {LOAD_ADDRESS + size:#x} 0xff {padded - size:#x}")

    def erase(self, offset: int, size: int):
        self.command(f"nand erase {offset:#x} {size:#x}", timeout=self.ERASE_TIMEOUT,
                     ok=rb"OK", fail=[rb"ERROR", rb"[Ff]ailed"])

    def write(self, offset: int, size: int):
        """Write size bytes (padded to a page) from RAM to NAND at offset.

        Plain nand write, not write.trimffs: on the MTCDT's U-Boot 2012.10,
        write.trimffs that has to skip a bad block reports "written: OK"
        and writes nothing.
        """
        self.command(f"nand write {LOAD_ADDRESS:#x} {offset:#x} {_round_up(size, NAND_PAGE):#x}",
                     timeout=self.WRITE_TIMEOUT, ok=rb"written: OK", fail=[rb"ERROR", rb"[Ff]ailed"])

    def flash(self, names: dict[str, str], sizes: dict[str, int], board_ip: str, server_ip: str,
              rootfs_crc: int | None = None):
        """Load and write the kernel and root filesystem, and erase config.

        With rootfs_crc, read the root filesystem back and check its CRC-32
        (see padded_crc32()) before going on.
        """
        b = self.board
        if not self.noop and not b.product_id.upper().startswith("MTCDT"):
            raise Error(f"board says product-id {b.product_id!r}; --reflash handles only MTCDT")
        self.command(f"setenv ipaddr {board_ip}")
        self.command(f"setenv serverip {server_ip}")
        if not self.noop:
            out = self.command("printenv ethaddr")
            if not re.search(rb"ethaddr=", out):
                if not b.mac:
                    raise Error("U-Boot has no ethaddr and the banner gave no mac-addr")
                self.command(f"setenv ethaddr {b.mac}")

        self.load(names["uimage"], sizes["uimage"])
        self.erase(UIMAGE_OFFSET, UIMAGE_SIZE)
        self.write(UIMAGE_OFFSET, sizes["uimage"])

        self.load(names["rootfs"], sizes["rootfs"])
        self.erase(ROOTFS_OFFSET, ROOTFS_SIZE)
        self.write(ROOTFS_OFFSET, sizes["rootfs"])
        if rootfs_crc is not None:
            self.verify(ROOTFS_OFFSET, sizes["rootfs"], rootfs_crc)

        self.erase(CONFIG_OFFSET, CONFIG_SIZE)
        self.command("saveenv", ok=rb"done|OK")

    def verify(self, offset: int, size: int, crc: int):
        """Read size bytes (padded to a page) back from NAND at offset and check their CRC-32."""
        padded = _round_up(size, NAND_PAGE)
        self.command(f"nand read {LOAD_ADDRESS:#x} {offset:#x} {padded:#x}", timeout=self.WRITE_TIMEOUT,
                     ok=rb"read: OK", fail=[rb"ERROR", rb"[Ff]ailed"])
        out = self.command(f"crc32 {LOAD_ADDRESS:#x} {padded:#x}")
        if self.noop:
            return
        m = re.search(rb"==> ([0-9a-fA-F]{8})", out)
        if not m:
            raise Error(f"crc32: no result in output: {out.decode('ascii', 'replace').strip()}")
        got = int(m.group(1), 16)
        if got != crc:
            raise Error(f"read back from NAND {offset:#x}: CRC-32 {got:08x}, expected {crc:08x}")
        self.logger.info("read back from NAND %#x: CRC-32 %08x matches", offset, got)

    def boot(self, extra_args: str = "") -> str:
        """Boot, and wait for a login prompt. Returns the mLinux version line, if seen.

        extra_args go on the end of bootargs for this boot only; the
        environment has already been saved, and isn't saved again.
        """
        if extra_args:
            if self.noop:
                self.logger.info("U-Boot> setenv bootargs <bootargs> %s", extra_args)
            else:
                out = self.command("printenv bootargs")
                m = re.search(rb"bootargs=([^\r\n]*)", out)
                if not m:
                    raise Error(f"U-Boot has no bootargs to add {extra_args!r} to")
                self.command(f"setenv bootargs {m.group(1).decode('ascii', 'replace').strip()} {extra_args}")
        self.logger.info("U-Boot> boot")
        if self.noop:
            return ""
        c = self.console
        c.send(b"boot\r")
        idx, m = c.expect([rb"login: ", rb"Kernel panic[^\r\n]*", rb"RomBOOT"], self.LOGIN_TIMEOUT)
        text = m.string[:m.end()]
        cmdline = re.findall(rb"Kernel command line: ([^\r\n]*)", text)
        if cmdline:
            self.logger.info("kernel command line: %s", cmdline[-1].decode("ascii", "replace"))
        if idx == 1:
            why = [w.decode("ascii", "replace") for w in re.findall(rb"Failed to execute [^\r\n]*", text)]
            raise Error(f"kernel panic: {m.group(0).decode('ascii', 'replace')}"
                        + "".join(f"; {w}" for w in why))
        if idx == 2:
            raise Error("the board reset during boot")
        v = re.findall(rb"mLinux (\d[\w.]*)", text)
        return v[-1].decode() if v else ""

##############################################################################
#
# Power
#
##############################################################################

def power_cycle(script: str, outlet: int, logger: logging.Logger, off_time: float = 5.0):
    """Switch the outlet off and on with script (e.g. ~/bin/np05b off|on N)."""
    path = str(pathlib.Path(script).expanduser())
    for state in ("off", "on"):
        logger.info("power %s outlet %d", state, outlet)
        done = subprocess.run([path, state, str(outlet)], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True)
        if done.returncode != 0:
            raise Error(f"{path} {state} {outlet} failed: {(done.stderr or done.stdout).strip()}")
        if state == "off":
            time.sleep(off_time)

def default_board_ip(server_ip: str) -> str:
    """Host .250 on the server's /24, outside the bench DHCP ranges."""
    net = ipaddress.IPv4Network(server_ip + "/24", strict=False)
    return str(net.network_address + 250)

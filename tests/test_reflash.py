##############################################################################
#
# Name: test_reflash.py
#
# Function:
#       Tests for reflash.py: the image checks, and the U-Boot dialog
#       against a simulated board on a fake serial port.
#
# Copyright notice and license:
#       See LICENSE.md
#
# Author:
#       Terry Moore
#
##############################################################################

import hashlib
import io
import logging
import pathlib
import re
import tarfile

import pytest

from ttn_mass_provision import reflash

logger = logging.getLogger("test_reflash")

BANNER = (b"\r\nU-Boot 2012.10-mtcdt-r6 (Dec 03 2017 - 02:58:12)\r\n\r\n"
          b"CPU: AT91SAM9G25\r\nNAND:  256 MiB\r\n"
          b"*** Warning - bad CRC, using default environment\r\n\r\n"
          b"vendor-id:  Multi-Tech Systems\r\nproduct-id: {product}\r\n"
          b"device-id:  19629512\r\nhw-version: MTCDT-0.1\r\n"
          b"mac-addr:   00:08:00:4a:45:05\r\nNet:   macb0\r\n"
          b"Hit any key to stop autoboot:  0 ")

class FakeBoard:
    """
    A serial port with a simulated MTCDT behind it: it prints the U-Boot
    banner, stops at a key, and answers the commands reflash sends.
    """
    def __init__(self, files: dict[str, int], product=b"MTCDT-246L",
                 ethaddr=True, tftp_short=False, tftp_retry=False, boot_output=None, crc=0x1234abcd):
        self.files = files
        self.out = BANNER.replace(b"{product}", product)
        self.stopped = False
        self.line = b""
        self.commands: list[str] = []
        self.ethaddr = ethaddr
        self.crc = crc
        self.tftp_short = tftp_short
        self.tftp_retry = tftp_retry
        self.boot_output = boot_output if boot_output is not None else (
            b"Starting kernel ...\r\nmLinux 5.3.31 mtcdt /dev/ttyS0\r\nmtcdt login: ")

    def read(self, n):
        data, self.out = self.out[:n], self.out[n:]
        return data

    def flush(self):
        pass

    def write(self, data: bytes):
        for ch in data:
            ch = bytes([ch])
            if not self.stopped:
                self.stopped = True
                self.out += b"\r\nU-Boot> "
                continue
            if ch == b"\x03":
                self.line = b""
                self.out += b"<INTERRUPT>\r\nU-Boot> "
            elif ch == b"\r":
                self.run(self.line.decode())
                self.line = b""
            else:
                self.line += ch
                self.out += ch

    def run(self, cmd: str):
        self.commands.append(cmd)
        out = b"\r\n"
        words = cmd.split()
        if not words:
            pass
        elif words[0] == "tftp":
            if self.tftp_retry:
                self.out += out + b"TFTP from server 192.168.4.200\r\nT T T T T T T T T T \r\nRetry count exceeded; starting again\r\n"
                return
            size = self.files[words[2]]
            if self.tftp_short:
                size -= 1
            out += b"done\r\nBytes transferred = %d (%x hex)\r\n" % (size, size)
        elif words[:2] == ["nand", "erase"]:
            out += b"Erasing at 0x0 -- 100% complete.\r\nOK\r\n"
        elif words[:2] == ["nand", "read"]:
            out += b" %d bytes read: OK\r\n" % int(words[4], 16)
        elif words[0] == "crc32":
            start, n = int(words[1], 16), int(words[2], 16)
            out += b"CRC32 for %08x ... %08x ==> %08x\r\n" % (start, start + n - 1, self.crc)
        elif words[:2] == ["printenv", "bootargs"]:
            out += b"bootargs=mem=256M console=ttyS0,115200 root=/dev/mtdblock8 ro rootfstype=jffs2\r\n"
        elif words[:2] == ["nand", "bad"]:
            out += b"\r\nDevice 0 bad blocks:\r\n"
        elif words[:2] == ["nand", "dump"]:
            out += b"Page %08x dump:\r\n\tff ff ff ff ff ff ff ff\r\nOOB:\r\n\tff ff ff ff ff ff ff ff\r\n" % int(words[2], 16)
        elif words[0] == "nand":
            out += b" %d bytes written: OK\r\n" % int(words[4], 16)
        elif words[0] == "printenv":
            out += b"ethaddr=00:08:00:4a:45:05\r\n" if self.ethaddr else b"## Error: \"ethaddr\" not defined\r\n"
        elif words[0] == "saveenv":
            out += b"Saving Environment to NAND...\r\nWriting to Nand... done\r\n"
        elif words[0] == "boot":
            self.out += out + self.boot_output
            return
        self.out += out + b"U-Boot> "

class Clock:
    """A clock that advances on every look, so timeouts end quickly."""
    def __init__(self):
        self.t = 0.0
    def __call__(self):
        self.t += 0.01
        return self.t

FILES = {"ttn_mass_provision/uImage.bin": 3436290, "ttn_mass_provision/rootfs.jffs2": 51051352}
NAMES = {"uimage": "ttn_mass_provision/uImage.bin", "rootfs": "ttn_mass_provision/rootfs.jffs2"}
SIZES = {"uimage": 3436290, "rootfs": 51051352}

def make(board: FakeBoard) -> reflash.Reflasher:
    return reflash.Reflasher(reflash.Console(board, io.BytesIO(), logger, clock=Clock()), logger)

def test_reads_banner_and_stops_autoboot():
    board = FakeBoard(FILES)
    r = make(board)
    b = r.power_on_to_prompt()
    assert b.product_id == "MTCDT-246L"
    assert b.mac == "00:08:00:4a:45:05"
    assert b.hw_version == "MTCDT-0.1"

def test_full_reflash_sends_expected_commands():
    board = FakeBoard(FILES)
    r = make(board)
    r.power_on_to_prompt()
    r.flash(NAMES, SIZES, "192.168.4.250", "192.168.4.200")
    assert r.boot() == "5.3.31"
    assert board.commands == [
        "setenv ipaddr 192.168.4.250",
        "setenv serverip 192.168.4.200",
        "printenv ethaddr",
        "tftp 0x22000000 ttn_mass_provision/uImage.bin",
        "mw.b 0x22346f02 0xff 0xfe",
        "nand erase 0x200000 0x600000",
        "nand write 0x22000000 0x200000 0x347000",
        "tftp 0x22000000 ttn_mass_provision/rootfs.jffs2",
        "mw.b 0x250afb58 0xff 0x4a8",
        "nand erase 0x1800000 0x8000000",
        "nand write 0x22000000 0x1800000 0x30b0000",
        "nand erase 0x800000 0x800000",
        "saveenv",
        "boot",
    ]

def test_page_aligned_image_needs_no_fill():
    files = {"ttn_mass_provision/uImage.bin": 0x347000, "ttn_mass_provision/rootfs.jffs2": 0x30b0000}
    board = FakeBoard(files)
    r = make(board)
    r.power_on_to_prompt()
    r.flash(NAMES, {"uimage": 0x347000, "rootfs": 0x30b0000}, "192.168.4.250", "192.168.4.200")
    assert not any(c.startswith("mw.b") for c in board.commands)

def test_sets_ethaddr_when_missing():
    board = FakeBoard(FILES, ethaddr=False)
    r = make(board)
    r.power_on_to_prompt()
    r.flash(NAMES, SIZES, "192.168.4.250", "192.168.4.200")
    assert "setenv ethaddr 00:08:00:4a:45:05" in board.commands

def test_refuses_other_products():
    board = FakeBoard(FILES, product=b"MTCAP-868-001A")
    r = make(board)
    r.power_on_to_prompt()
    with pytest.raises(reflash.Error, match="only MTCDT"):
        r.flash(NAMES, SIZES, "192.168.4.250", "192.168.4.200")
    assert board.commands == []

def test_short_tftp_stops_before_erase():
    board = FakeBoard(FILES, tftp_short=True)
    r = make(board)
    r.power_on_to_prompt()
    with pytest.raises(reflash.Error, match="expected 3436290"):
        r.flash(NAMES, SIZES, "192.168.4.250", "192.168.4.200")
    assert not any(c.startswith("nand") for c in board.commands)

def test_tftp_retry_stops_at_once():
    board = FakeBoard(FILES, tftp_retry=True)
    r = make(board)
    r.power_on_to_prompt()
    with pytest.raises(reflash.Error, match="Retry count exceeded"):
        r.flash(NAMES, SIZES, "192.168.4.250", "192.168.4.200")
    assert not any(c.startswith("nand") for c in board.commands)

def test_kernel_panic_is_an_error():
    board = FakeBoard(FILES, boot_output=b"Kernel panic - not syncing: VFS: Unable to mount root fs\r\n")
    r = make(board)
    r.power_on_to_prompt()
    r.flash(NAMES, SIZES, "192.168.4.250", "192.168.4.200")
    with pytest.raises(reflash.Error, match="kernel panic"):
        r.boot()

def test_read_back_checks_crc():
    board = FakeBoard(FILES)
    r = make(board)
    r.power_on_to_prompt()
    r.flash(NAMES, SIZES, "192.168.4.250", "192.168.4.200", rootfs_crc=0x1234abcd)
    i = board.commands.index("nand read 0x22000000 0x1800000 0x30b0000")
    assert board.commands[i - 1] == "nand write 0x22000000 0x1800000 0x30b0000"
    assert board.commands[i + 1] == "crc32 0x22000000 0x30b0000"

def test_read_back_mismatch_stops_before_config_erase():
    board = FakeBoard(FILES, crc=0xdeadbeef)
    r = make(board)
    r.power_on_to_prompt()
    with pytest.raises(reflash.Error, match="CRC-32 deadbeef, expected 1234abcd"):
        r.flash(NAMES, SIZES, "192.168.4.250", "192.168.4.200", rootfs_crc=0x1234abcd)
    assert "nand erase 0x800000 0x800000" not in board.commands

def test_boot_args_added_for_one_boot_and_failure_reported():
    board = FakeBoard(FILES, boot_output=b"Kernel command line: x init=/sbin/init\r\n"
                      b"Failed to execute /sbin/init (error -2)\r\n"
                      b"Kernel panic - not syncing: Requested init /sbin/init failed (error -2).\r\n")
    r = make(board)
    r.power_on_to_prompt()
    r.flash(NAMES, SIZES, "192.168.4.250", "192.168.4.200")
    with pytest.raises(reflash.Error, match=r"Failed to execute /sbin/init \(error -2\)"):
        r.boot("init=/sbin/init")
    assert board.commands[-3:] == [
        "printenv bootargs",
        "setenv bootargs mem=256M console=ttyS0,115200 root=/dev/mtdblock8 ro rootfstype=jffs2 init=/sbin/init",
        "boot",
    ]
    assert "saveenv" not in board.commands[-3:]

def test_padded_crc32(tmp_path):
    import zlib
    f = tmp_path / "x"
    f.write_bytes(b"abc")
    assert reflash.padded_crc32(f) == zlib.crc32(b"abc" + b"\xff" * (0x800 - 3))

def test_timeout_reports_last_output():
    board = FakeBoard(FILES, boot_output=b"Starting kernel ...\r\n")
    r = make(board)
    r.LOGIN_TIMEOUT = 1
    r.power_on_to_prompt()
    r.flash(NAMES, SIZES, "192.168.4.250", "192.168.4.200")
    with pytest.raises(reflash.Error, match="timed out"):
        r.boot()

def test_default_board_ip():
    assert reflash.default_board_ip("192.168.4.200") == "192.168.4.250"

# the image

def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()

def _make_image(tmp: pathlib.Path, members: dict[str, bytes]) -> str:
    """Write an upgrade.bin and md5sums.txt under tmp; return a file: URL."""
    site = tmp / "site"
    site.mkdir()
    binpath = site / reflash.UPGRADE_BIN
    with tarfile.open(binpath, "w") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    (site / "md5sums.txt").write_text(f"{_md5(binpath.read_bytes())}  {reflash.UPGRADE_BIN}\n")
    return site.as_uri()

def _members(kernel=b"K" * 1000, rootfs=b"R" * 5000, model=b"mtcdt\n"):
    return {"uImage.bin": kernel, "uImage.bin.md5": f"{_md5(kernel)}  uImage.bin\n".encode(),
            "rootfs.jffs2": rootfs, "rootfs.jffs2.md5": f"{_md5(rootfs)}  rootfs.jffs2\n".encode(),
            "model": model}

def test_fetch_image_checks_and_extracts(tmp_path):
    url = _make_image(tmp_path, _members())
    image = reflash.fetch_image(url, tmp_path / "cache", logger)
    assert image.uimage.read_bytes() == b"K" * 1000
    assert image.rootfs.read_bytes() == b"R" * 5000
    # a second fetch uses the cached copy
    image = reflash.fetch_image(url, tmp_path / "cache", logger)
    assert image.rootfs.exists()

def test_fetch_image_rejects_other_model(tmp_path):
    url = _make_image(tmp_path, _members(model=b"mtcap\n"))
    with pytest.raises(reflash.Error, match="not mtcdt"):
        reflash.fetch_image(url, tmp_path / "cache", logger)

def test_fetch_image_rejects_bad_inner_md5(tmp_path):
    m = _members()
    m["rootfs.jffs2.md5"] = b"0" * 32 + b"  rootfs.jffs2\n"
    url = _make_image(tmp_path, m)
    with pytest.raises(reflash.Error, match="rootfs.jffs2: md5"):
        reflash.fetch_image(url, tmp_path / "cache", logger)

def test_fetch_image_rejects_unexpected_members(tmp_path):
    m = _members()
    m["../evil"] = b"x"
    url = _make_image(tmp_path, m)
    with pytest.raises(reflash.Error, match="unexpected contents"):
        reflash.fetch_image(url, tmp_path / "cache", logger)

def test_fetch_image_rejects_bad_download(tmp_path):
    url = _make_image(tmp_path, _members())
    site = pathlib.Path(url[len("file://"):])
    (site / "md5sums.txt").write_text("0" * 32 + "  " + reflash.UPGRADE_BIN + "\n")
    with pytest.raises(reflash.Error, match="md5 doesn't match"):
        reflash.fetch_image(url, tmp_path / "cache", logger)

def test_stage_image(tmp_path):
    url = _make_image(tmp_path, _members())
    image = reflash.fetch_image(url, tmp_path / "cache", logger)
    names = reflash.stage_image(image, tmp_path / "tftp")
    assert names == NAMES
    assert (tmp_path / "tftp" / "ttn_mass_provision" / "rootfs.jffs2").read_bytes() == b"R" * 5000

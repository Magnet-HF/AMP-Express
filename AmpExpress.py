#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
#
# AmpExpress -- Copyright (C) 2026 K7RIE, for MagNet (Magnet-HF).
# Contains code ported from flamp and flmsg, Copyright (C) 2010 and later
# Dave Freese, W1HKJ, licensed under the GNU GPL version 3 or later.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program (LICENSE).  If not, see <https://www.gnu.org/licenses/>.
"""
AmpExpress -- single-file build.

This file merges the whole AmpExpress project (codec.py, compress.py,
amp_encoder.py, amp_decoder.py, flmsg_wrap.py, encode_file.py, gui.py)
into one standalone script. No behavior was changed -- this is a straight
concatenation with the cross-file `import` statements removed, since
everything now lives in one namespace. See the section banners below for
where each original file's code begins.

A standalone, cross-platform (Windows/Linux/Mac) tool that creates
flamp-compatible AMP-2 v3.0 encoded files -- the same compressed,
checksummed, block-split format flamp builds before transmitting --
without needing fldigi or a radio. Includes an FLMSG relay mode that
reproduces the normal FLAMP -> FLMSG blank-form -> `.b2s` workflow,
including the hash-prefixed filename.

Usage
-----
GUI (default, no arguments):
    python3 AmpExpress.py

Command line (plain AMP output only, no flmsg wrapper) -- pass any
arguments and it behaves exactly like the original encode_file.py:
    python3 AmpExpress.py myfile.pdf --call N0CALL -o myfile.amp

Requirements: Python 3.9+ with tkinter (only needed for the GUI path).
Run `python3 install.py` to install the optional extras listed in
requirements.txt (drag-and-drop, PGP signing fallback) -- or on Windows
just double-click install_windows.bat, which also builds AmpExpress.exe
and puts a shortcut on the desktop.
"""

__version__ = "2.0.1"
APP_NAME = "AmpExpress"

import argparse
import base64 as _b64
import json
import lzma
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback


def _run(*args, **kwargs):
    """subprocess.run, but on Windows never pops up a console window.

    The packaged AmpExpress.exe is a windowed (no-console) program; without
    CREATE_NO_WINDOW every call to gpg.exe flashes a black console window.
    On Linux/macOS this is exactly subprocess.run."""
    if sys.platform.startswith("win"):
        kwargs.setdefault("creationflags", getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return subprocess.run(*args, **kwargs)


# ===========================================================================
# codec.py -- CRC16 checksum + base64/base128/base256 encoders
#
# Ports of flamp's checksum and base-N text encoders.
#
# Ported from (flamp v2.2.14 / github.com/w1hkj/flamp):
#   - src/include/crc16.h      -> crc16()
#   - src/utils/base64.cxx     -> encode_base64() / decode_base64()  (standard RFC 4648, no wrapping)
#   - src/utils/base128.cxx    -> encode_base128() / decode_base128()
#   - src/utils/base256.cxx    -> encode_base256() / decode_base256()
#
# base128 and base256 both use the same "escape" scheme, which substitutes
# two-character sequences for control characters and ':' that some modems
# can't carry cleanly. Ported exactly from base128.cxx / base256.cxx.
# ===========================================================================

# ---------------------------------------------------------------------------
# CRC16 (flamp's Ccrc16 class -- this is CRC-16/MODBUS: poly 0xA001 reflected,
# init 0xFFFF, no final xor)
# ---------------------------------------------------------------------------

def crc16(data: bytes) -> str:
    """Return the 4-hex-digit uppercase checksum flamp embeds in each line."""
    crcval = 0xFFFF
    for byte in data:
        crcval ^= byte
        for _ in range(8):
            if crcval & 1:
                crcval = (crcval >> 1) ^ 0xA001
            else:
                crcval = crcval >> 1
    return "%04X" % (crcval & 0xFFFF)


# ---------------------------------------------------------------------------
# base64 -- standard RFC 4648 alphabet, flamp uses it with crlf=False (no
# line wrapping), so Python's stdlib base64 module is byte-for-byte
# equivalent. No porting needed here.
# ---------------------------------------------------------------------------

def encode_base64(data: bytes) -> str:
    return _b64.b64encode(data).decode("ascii")


def decode_base64(text: str) -> bytes:
    # validate=True matches flamp's real decoder, which explicitly rejects
    # any character outside the base64 alphabet (dtable[c] & 0x80 check in
    # base64.cxx) rather than silently ignoring it.
    return _b64.b64decode(text, validate=True)


# ---------------------------------------------------------------------------
# Shared escape scheme used by base128 and base256 (base128.cxx / base256.cxx
# escape()). Substitutes 2-char sequences for control chars, ':', '^', 0x7F,
# 0xFF -- characters some digital modems can't pass through untouched.
# ---------------------------------------------------------------------------

_ESCAPE_MAP = {
    0x3A: "::",   # ':'
    0x00: ":0",
    0x01: ":1",
    0x02: ":2",
    0x03: ":3",
    0x04: ":4",
    0x05: ":5",
    0x06: ":6",
    0x07: ":7",
    0x08: ":8",
    0x09: ":9",
    0x0A: ":A",   # '\n'
    0x0D: ":B",   # '\r'
    0x5E: ":C",   # '^'
    0x7F: ":D",
    0xFF: ":E",
}
_UNESCAPE_MAP = {v[1]: bytes([k]) if k not in (0x3A,) else b":" for k, v in _ESCAPE_MAP.items()}
_UNESCAPE_MAP[":"] = b":"  # second ':' in "::" maps back to a single ':'


def _escape(data: bytes) -> str:
    out = []
    for byte in data:
        out.append(_ESCAPE_MAP.get(byte, chr(byte)))
    return "".join(out)


def _unescape(text: str) -> bytes:
    out = bytearray()
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == ":":
            i += 1
            code = text[i]
            out += _UNESCAPE_MAP[code]
        else:
            out.append(ord(ch))
        i += 1
    return bytes(out)


# ---------------------------------------------------------------------------
# base128 -- packs 7 input bytes into 8 output bytes, each carrying 7 bits
# (values 0-127), so the result is safe for modems that can't pass full
# 8-bit data. Ported from base128::encode / base128::decode.
# ---------------------------------------------------------------------------

def encode_base128(data: bytes) -> str:
    header = "%d\n" % len(data)
    out = bytearray()
    n = len(data)
    i = 0
    while i < n:
        chunk = data[i:i + 7]
        igroup = list(chunk) + [0] * (7 - len(chunk))
        ogroup = [
            (igroup[0] >> 1) & 0x7F,
            ((igroup[0] << 6) & 0x40) | ((igroup[1] >> 2) & 0x3F),
            ((igroup[1] << 5) & 0x60) | ((igroup[2] >> 3) & 0x1F),
            ((igroup[2] << 4) & 0x70) | ((igroup[3] >> 4) & 0x0F),
            ((igroup[3] << 3) & 0x78) | ((igroup[4] >> 5) & 0x07),
            ((igroup[4] << 2) & 0x7C) | ((igroup[5] >> 6) & 0x03),
            ((igroup[5] << 1) & 0x7E) | ((igroup[6] >> 7) & 0x01),
            igroup[6] & 0x7F,
        ]
        out += bytes(ogroup)
        i += 7
    return header + _escape(bytes(out))


def decode_base128(text: str) -> bytes:
    nl = text.index("\n")
    nbr = int(text[:nl])
    body = _unescape(text[nl + 1:])
    if len(body) % 8:
        raise ValueError("base128: encoded length not a multiple of 8")

    out = bytearray()
    k = 0
    while len(out) < nbr:
        b = body[k:k + 8]
        k += 8
        o = [
            ((b[0] << 1) & 0xFE) | ((b[1] >> 6) & 0x01),
            ((b[1] << 2) & 0xFC) | ((b[2] >> 5) & 0x03),
            ((b[2] << 3) & 0xF8) | ((b[3] >> 4) & 0x07),
            ((b[3] << 4) & 0xF0) | ((b[4] >> 3) & 0x0F),
            ((b[4] << 5) & 0xE0) | ((b[5] >> 2) & 0x1F),
            ((b[5] << 6) & 0xC0) | ((b[6] >> 1) & 0x3F),
            ((b[6] << 7) & 0x80) | (b[7] & 0x7F),
        ]
        for byte in o:
            if len(out) < nbr:
                out.append(byte & 0xFF)
    return bytes(out)


# ---------------------------------------------------------------------------
# base256 -- no bit-packing at all, just the escape scheme applied straight
# to the raw bytes. Ported from base256::encode / base256::decode.
# ---------------------------------------------------------------------------

def encode_base256(data: bytes) -> str:
    header = "%d\n" % len(data)
    return header + _escape(data)


def decode_base256(text: str) -> bytes:
    nl = text.index("\n")
    body = text[nl + 1:]
    return _unescape(body)


# ===========================================================================
# compress.py -- LZMA compression + base-N encoding + marker wrapping
#
# Python port of flamp's compress_maybe()/decompress_maybe() (src/utils/file_io.cxx).
#
# flamp calls the LZMA SDK's LzmaCompress(..., level=9, dictSize=0, lc=-1,
# lp=-1, pb=-1, fb=-1, numThreads=-1). Tracing through LzmaEncProps_Normalize
# in the bundled LZMA SDK (src/lzma/LzmaEnc.c), those settings resolve to:
#
#     dictSize = 1 << 26   (64 MB, since level == 9)
#     lc = 3, lp = 0, pb = 2
#     fb (nice_len) = 64
#
# The wire format flamp writes (and reads back) is:
#
#     b"\x01LZMA" + origlen(4 bytes, big-endian/network order) +
#     props(5 bytes) + compressed_data
#
# where props is the standard LZMA1 5-byte properties header:
#     byte 0            = (pb * 5 + lp) * 9 + lc
#     bytes 1-4 (LE)     = dictSize
#
# If compression doesn't actually shrink the data, flamp falls back to
# sending the raw bytes unmodified (no LZMA_STR marker at all).
# ===========================================================================

LZMA_STR = b"\x01LZMA"

DICT_SIZE = 1 << 26
LC, LP, PB = 3, 0, 2
NICE_LEN = 64

# flamp wraps base-N-encoded data with these markers (file_io.cxx). They are
# part of the actual data stream -- included in block-splitting and
# checksums -- and the receiver auto-detects which base was used by finding
# whichever marker is present, rather than relying on a pre-shared setting.
B_START = {64: "[b64:start]", 128: "[b128:start]", 256: "[b256:start]"}
B_END = {64: "\n[b64:end]", 128: "\n[b128:end]", 256: "\n[b256:end]"}

# Bytes that make a payload "binary" (file_io.cxx's not_allowed[] table):
# control chars 0x00-0x09, DEL (0x7F), and 0xFF. Note 0x0A/0x0D (LF/CR) and
# the rest of the control range are explicitly allowed.
_NOT_ALLOWED = frozenset(list(range(0, 10)) + [0x7F, 0xFF])


def is_binary(data: bytes) -> bool:
    return any(b in _NOT_ALLOWED for b in data)


def _lzma1_filters():
    return [{
        "id": lzma.FILTER_LZMA1,
        "dict_size": DICT_SIZE,
        "lc": LC,
        "lp": LP,
        "pb": PB,
        "mode": lzma.MODE_NORMAL,
        "nice_len": NICE_LEN,
        "mf": lzma.MF_BT4,
        "depth": 0,
    }]


def _encode_props(dict_size: int, lc: int, lp: int, pb: int) -> bytes:
    byte0 = (pb * 5 + lp) * 9 + lc
    return bytes([byte0]) + struct.pack("<I", dict_size)


def _decode_props(props: bytes):
    byte0 = props[0]
    lc = byte0 % 9
    remainder = byte0 // 9
    lp = remainder % 5
    pb = remainder // 5
    dict_size = struct.unpack("<I", props[1:5])[0]
    return dict_size, lc, lp, pb


def lzma_compress_raw(data: bytes) -> bytes:
    """Raw LZMA1 stream (no container), matching flamp's encoder settings."""
    comp = lzma.LZMACompressor(format=lzma.FORMAT_RAW, filters=_lzma1_filters())
    return comp.compress(data) + comp.flush()


def lzma_decompress_raw(compressed: bytes, dict_size: int, lc: int, lp: int, pb: int, unpacked_size: int) -> bytes:
    filters = [{
        "id": lzma.FILTER_LZMA1,
        "dict_size": dict_size,
        "lc": lc, "lp": lp, "pb": pb,
    }]
    decomp = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filters)
    out = decomp.decompress(compressed, max_length=unpacked_size)
    return out


def compress_maybe(data: bytes, try_compress: bool = True) -> bytes:
    """Port of file_io.cxx compress_maybe(), pre-base-N-encoding stage."""
    if not try_compress:
        return data

    compressed = lzma_compress_raw(data)
    props = _encode_props(DICT_SIZE, LC, LP, PB)
    origlen = struct.pack(">I", len(data))  # network byte order == big-endian
    packet = LZMA_STR + origlen + props + compressed

    if len(packet) >= len(data):
        # flamp's fallback: compression didn't help, send raw
        return data
    return packet


def decompress_maybe(data: bytes) -> bytes:
    """Port of file_io.cxx decompress_maybe()."""
    if not data.startswith(LZMA_STR):
        return data
    rest = data[len(LZMA_STR):]
    origlen = struct.unpack(">I", rest[0:4])[0]
    props = rest[4:9]
    compressed = rest[9:]
    dict_size, lc, lp, pb = _decode_props(props)
    return lzma_decompress_raw(compressed, dict_size, lc, lp, pb, origlen)


# ---------------------------------------------------------------------------
# Combined pipeline matching file_io.cxx's compress_maybe(string&, int, bool)
# -- this is the piece the encoder actually calls. It's NOT just compression:
# it's compression + base-N encoding + start/end marker wrapping, all as one
# step, because the wrapped result (not the raw compressed bytes) is what
# gets block-split. Getting this wrong is exactly what broke round-tripping
# before -- base-N encoding without the [b64:start]/[b64:end] wrapper
# produces data a real flamp/fldigi receiver can't recognize or decode.
# ---------------------------------------------------------------------------

_BASE_ENCODERS = {64: encode_base64, 128: encode_base128, 256: encode_base256}
_BASE_DECODERS = {64: decode_base64, 128: decode_base128, 256: decode_base256}


def encode_payload(raw: bytes, base: int, try_compress: bool) -> str:
    """Full port of compress_maybe(): compress (or not), base-N encode +
    wrap (conditionally), return the text ready for block-splitting."""
    if base not in _BASE_ENCODERS:
        raise ValueError("base must be 64, 128, or 256")

    if try_compress:
        bufbytes = compress_maybe(raw, try_compress=True)  # LZMA_STR+... or raw fallback
        encoded = _BASE_ENCODERS[base](bufbytes)
        return B_START[base] + encoded + B_END[base]
    else:
        if is_binary(raw):
            encoded = _BASE_ENCODERS[base](raw)
            return B_START[base] + encoded + B_END[base]
        else:
            # Plain, non-binary text: sent through completely unencoded.
            return raw.decode("latin-1")


def decode_payload(text: str) -> bytes:
    """Full port of decompress_maybe(): auto-detects which base marker (if
    any) is present, decodes it, and LZMA-decompresses if the result starts
    with the LZMA marker."""
    for base, start_marker in B_START.items():
        p0 = text.find(start_marker)
        if p0 == -1:
            continue
        p1 = p0 + len(start_marker)
        end_marker = B_END[base]
        p2 = text.find(end_marker, p1)
        if p2 == -1:
            raise ValueError(f"found {start_marker!r} but no matching {end_marker!r}")
        encoded = text[p1:p2]
        decoded_bytes = _BASE_DECODERS[base](encoded)
        return decompress_maybe(decoded_bytes)

    # No marker found at all -- plain, non-binary text sent as-is.
    return text.encode("latin-1")


# ===========================================================================
# amp_encoder.py -- builds AMP-2 header lines and data blocks
#
# Python port of flamp's cAmp class (src/utils/amp.cxx / include/amp.h) --
# the piece that assembles AMP-2 v3.0 header lines and checksummed data
# blocks from a compressed+base-N-encoded payload.
#
# Line format (every line flamp emits looks like this):
#
#     <TYPE length checksum>content\n
#
#   TYPE      one of: FILE, ID, DTTM, SIZE, DESC, DATA, PROG, CNTL
#   length    decimal length of `content`
#   checksum  4-hex-digit CRC16 of `content`
#   content   varies by type (see each _*_header() method below)
#
# `content` for header lines is "{hash}...", and for data blocks is
# "{hash:blocknumber}<slice of encoded data>". `hash` is a 4-hex-digit CRC16
# computed once per file from its identifying metadata (see file_hash()).
# ===========================================================================

LTYPES = {
    "FILE": "<FILE ",
    "ID":   "<ID ",
    "DTTM": "<DTTM ",
    "SIZE": "<SIZE ",
    "DESC": "<DESC ",
    "DATA": "<DATA ",
    "PROG": "<PROG ",
    "CNTL": "<CNTL ",
}

# Shown in the PROG header line. flamp embeds its own name/version here;
# it's informational only (receivers don't validate against it), so set
# this to whatever identifies your tool -- or match your flamp version
# for familiarity.
PROGRAM_NAME = "FLAMP"
PROGRAM_VERSION = "2.2.14"

BASE_NAMES = {64: "base64", 128: "base128", 256: "base256"}


def _line(ltype: str, content: str) -> str:
    """Build one '<TYPE length checksum>content\\n' line."""
    return "%s%d %s>%s\n" % (LTYPES[ltype], len(content), crc16(content.encode("latin-1")), content)


class AmpEncoder:
    def __init__(
        self,
        call: str,
        callto: str = "QST",
        info: str = "",
        description: str = "",
        blocksize: int = 64,
        base: int = 64,             # 64, 128, or 256
        compress: bool = True,
        repeat: int = 1,            # how many times to repeat the data blocks
        header_repeat: int = 1,     # how many times to repeat the header lines
    ):
        if base not in BASE_NAMES:
            raise ValueError("base must be 64, 128, or 256")
        if not (16 <= blocksize <= 2048):
            raise ValueError("blocksize must be between 16 and 2048 (matches flamp's UI range)")

        self.call = call
        self.callto = callto or "QST"
        self.info = info
        self.description = description
        self.blocksize = blocksize
        self.base = base
        self.compress = compress
        self.repeat = max(1, repeat)
        self.header_repeat = max(1, header_repeat)

    # -- file hash: identifies this exact file+settings combination -----

    def _file_hash(self, dttm: str, filename: str) -> str:
        chksumdata = "%s:%s" % (dttm, filename)
        chksumdata += "1" if self.compress else "0"
        chksumdata += BASE_NAMES[self.base]
        chksumdata += str(self.blocksize)
        return crc16(chksumdata.encode("latin-1"))

    # -- header line builders --------------------------------------------

    def _program_header(self, file_hash: str) -> str:
        content = "{%s}%s %s" % (file_hash, PROGRAM_NAME, PROGRAM_VERSION)
        return _line("PROG", content)

    def _file_header(self, file_hash: str, dttm: str, filename: str) -> str:
        content = "{%s}%s:%s" % (file_hash, dttm, filename)
        return _line("FILE", content)

    def _id_header(self, file_hash: str) -> str:
        content = "{%s}%s %s" % (file_hash, self.call, self.info)
        return _line("ID", content)

    def _size_header(self, file_hash: str, encoded_len: int, numblocks: int) -> str:
        content = "{%s}%d %d %d" % (file_hash, encoded_len, numblocks, self.blocksize)
        return _line("SIZE", content)

    def _desc_header(self, file_hash: str) -> str:
        content = "{%s}%s" % (file_hash, self.description)
        return _line("DESC", content)

    def _data_block(self, file_hash: str, encoded_data: str, index: int) -> str:
        chunk = encoded_data[(index - 1) * self.blocksize: index * self.blocksize]
        content = "{%s:%d}%s" % (file_hash, index, chunk)
        return _line("DATA", content)

    def _data_eof(self, file_hash: str) -> str:
        return _line("CNTL", "{%s:EOF}" % file_hash)

    def _data_eot(self, file_hash: str) -> str:
        return _line("CNTL", "{%s:EOT}" % file_hash)

    # -- reusable core: builds just the AMP header/data block, no envelope --

    def build_amp_block(self, path: str):
        """Read the file at `path`, return (file_hash, amp_block_text) -- the
        AMP-2 header lines + data blocks + EOF/EOT, with NO greeting line.
        This is the piece both encode_file() (flamp-style, with its own
        greeting) and the FLMSG relay wrapper (its own envelope) build on."""
        with open(path, "rb") as f:
            raw = f.read()

        filename = os.path.basename(path)
        mtime = os.path.getmtime(path)
        dttm = time.strftime("%Y%m%d%H%M%S", time.gmtime(mtime))

        file_hash = self._file_hash(dttm, filename)

        encoded_data = encode_payload(raw, base=self.base, try_compress=self.compress)

        numblocks = math.ceil(len(encoded_data) / self.blocksize) if encoded_data else 0

        out = []
        for _ in range(self.header_repeat):
            out.append(self._program_header(file_hash))
            out.append(self._file_header(file_hash, dttm, filename))
            out.append(self._id_header(file_hash))
            out.append(self._size_header(file_hash, len(encoded_data), numblocks))
            if self.description:
                out.append(self._desc_header(file_hash))

        for _ in range(self.repeat):
            for i in range(1, numblocks + 1):
                out.append(self._data_block(file_hash, encoded_data, i))
            out.append(self._data_eof(file_hash))

        out.append(self._data_eot(file_hash))

        return file_hash, "".join(out)

    # -- top-level entry point (flamp-style output, with its own greeting) --

    def encode_file(self, path: str) -> str:
        """Read the file at `path`, return the full AMP-2 text stream as a
        string, including flamp's own 'CALLTO DE CALL' greeting line."""
        file_hash, amp_block = self.build_amp_block(path)
        greeting = "%s DE %s\n\n" % (self.callto.upper(), self.call.upper())
        return greeting + amp_block


# ===========================================================================
# amp_decoder.py -- reverses amp_encoder.py, verifying checksums and
# reassembling the original file
#
# Reverse of amp_encoder.py -- parses an AMP-2 text stream, verifies every
# line's checksum, reassembles the data blocks, and decodes/decompresses back
# to the original file bytes. Used to validate encode_file.py's output.
#
# This is NOT a port of flamp's RX code (which handles partial/out-of-order
# reception over a real radio link) -- it's a straight-line validator that
# assumes a complete, in-order stream, which is exactly what our own encoder
# produces.
# ===========================================================================

# Matches flamp's real receiver algorithm (rx_parse_buffer() in amp.cxx):
# find "<TYPE ", read the declared length + 4-hex checksum, find the next
# ">", then consume EXACTLY `length` characters as content -- regardless of
# what's inside them (embedded '\n' from base128/256's length-prefix is
# valid content, not a line terminator; the parser is length-delimited,
# not newline-delimited).
TAG_START_RE = re.compile(r"<(\w+) (\d+) ([0-9A-Fa-f]{4})>")


class AmpDecodeError(Exception):
    pass


def parse_and_validate(text: str, verbose: bool = False):
    """Length-delimited parse of the whole stream, verifying every checksum."""
    lines = []
    pos = 0
    n = len(text)
    while pos < n:
        m = TAG_START_RE.search(text, pos)
        if not m:
            break  # no more tags; trailing whitespace/newlines are fine
        ltype, length_str, chk = m.group(1), m.group(2), m.group(3)
        expected_len = int(length_str)
        content_start = m.end()
        content_end = content_start + expected_len
        if content_end > n:
            raise AmpDecodeError(f"at offset {m.start()}: declared length {expected_len} runs past end of stream")
        content = text[content_start:content_end]
        actual_chk = crc16(content.encode("latin-1"))
        if actual_chk.upper() != chk.upper():
            raise AmpDecodeError(f"<{ltype}> at offset {m.start()}: checksum mismatch, header says {chk}, computed {actual_chk}")
        lines.append((ltype, content))
        if verbose:
            print(f"  <{ltype}> len={expected_len} chk={chk} OK")
        pos = content_end
    return lines


def decode_stream(text: str, verbose: bool = False) -> bytes:
    """Full reverse pipeline: parse -> verify -> reassemble -> base-N decode -> decompress."""
    lines = parse_and_validate(text, verbose=verbose)

    size_content = None
    base_str = None
    compress_flag = None
    data_chunks = {}  # index -> chunk string

    # First pass: find SIZE line (gives numblocks + blocksize) and gather DATA blocks.
    for ltype, content in lines:
        if ltype == "SIZE":
            # content = "{hash}encoded_len numblocks blocksize"
            m = re.match(r"^\{[0-9A-Fa-f]{4}\}(\d+) (\d+) (\d+)$", content)
            if not m:
                raise AmpDecodeError(f"malformed SIZE content: {content!r}")
            size_content = tuple(int(x) for x in m.groups())
        elif ltype == "DATA":
            m = re.match(r"^\{([0-9A-Fa-f]{4}):(\d+)\}(.*)$", content, re.DOTALL)
            if not m:
                raise AmpDecodeError(f"malformed DATA content: {content!r}")
            _hash, idx, chunk = m.groups()
            data_chunks[int(idx)] = chunk  # last-write-wins, matches flamp's "fill" semantics

    if size_content is None:
        raise AmpDecodeError("no SIZE line found")

    encoded_len, numblocks, blocksize = size_content

    missing = [i for i in range(1, numblocks + 1) if i not in data_chunks]
    if missing:
        raise AmpDecodeError(f"missing {len(missing)} block(s): {missing[:10]}{'...' if len(missing) > 10 else ''}")

    encoded_data = "".join(data_chunks[i] for i in range(1, numblocks + 1))
    if len(encoded_data) != encoded_len:
        raise AmpDecodeError(f"reassembled length {len(encoded_data)} != SIZE-declared length {encoded_len}")

    # flamp's real decompress_maybe() auto-detects which base was used by
    # finding the [b64:start]/[b128:start]/[b256:start] marker embedded in
    # the data itself -- no separate "which base" setting needed.
    return decode_payload(encoded_data)


# ===========================================================================
# flmsg_wrap.py -- wraps an AMP block in flmsg's blank-form envelope
#
# Wraps an AMP-encoded block in flmsg's "blank form" envelope, matching the
# structure flmsg produces when you paste flamp output into a blank form and
# save it as .b2s -- ported from flmsg's real source (w1hkj/flmsg,
# flmsg.cxx's header()/lineout()/update_header(), and blank-dnd/blank.cxx).
#
# Every field here uses the same pattern: `lineout(field, data)` writes
# "{field}{len(data)} {data}\n" -- a self-describing length-prefixed field,
# the same trick AMP itself uses for its <TYPE len chk> lines. This was
# confirmed directly against a real flmsg-generated file: the ":mg:" field
# that looks like a message sequence number is actually just len(body).
# ===========================================================================

FLMSG_VERSION = "4.0.24"  # informational only, like flamp's PROG version


def lineout(field: str, data: str) -> str:
    """Port of flmsg.cxx's lineout(): a length-prefixed field line."""
    if not data:
        return ""
    return "%s%d %s\n" % (field, len(data), data)


def _header_timestamp(call: str) -> str:
    """Port of update_header()'s dt: szDate(4) + szTime(6), both UTC.
    Confirmed from source: szDate case 4 is '%Y%d%m' (year, DAY, then
    month -- not the usual YYYYMMDD order), szTime case 6 is '%H%M%S'."""
    now = time.gmtime()
    date_part = time.strftime("%Y%d%m", now)
    time_part = time.strftime("%H%M%S", now)
    return "\n%s %s%s" % (call.upper(), date_part, time_part)


def build_relay_b2s(
    source_path: str,
    call: str,
    blocksize: int = 64,
    base: int = 64,
    compress: bool = True,
    flmsg_version: str = FLMSG_VERSION,
):
    """
    Build the AMP relay BODY for a source .b2s/.k2s (or any file). Returns
    (output_filename, file_content_str).

    NOTE: this deliberately does NOT include flmsg's envelope header
    (`<flmsg>version`, `:hdr_fm:`, `:hdr_ed:`, `<blankform>`, `:mg:`) --
    that block was removed on request. What's returned here is exactly the
    "DE CALL / FLAMP Relay / <amp block> / DE CALL" body text, i.e. what you
    would paste INTO flmsg's blank form; flmsg itself stamps the real
    envelope (with its own live timestamp) when you save it from there, so
    embedding our own guessed hdr_fm/hdr_ed value was redundant. This means
    the output is no longer byte-identical to a real flmsg-SAVED .b2s file
    the way earlier versions were validated to be -- it's one step upstream
    of that now.

    output_filename is "{file_hash}_{original_filename}" -- the same
    "Q-code"-prefixed naming convention as flamp/flmsg produce, where
    file_hash is the 4-hex-digit CRC16 identifier embedded in every AMP
    line for this file (technically not a ham radio Q code, but that's
    the identifier being referred to). The original extension (.b2s or
    .k2s, whatever the source file used) is preserved as-is.
    """
    encoder = AmpEncoder(
        call=call,
        blocksize=blocksize,
        base=base,
        compress=compress,
    )
    file_hash, amp_block = encoder.build_amp_block(source_path)

    call_up = call.upper()

    body_text = "DE %s\n\nFLAMP Relay\n\n%s\nDE %s" % (call_up, amp_block, call_up)

    output_filename = "%s_%s" % (file_hash, os.path.basename(source_path))

    return output_filename, body_text


def wrap_flmsg_envelope(body_text: str, call: str, flmsg_version: str = FLMSG_VERSION) -> str:
    """Wrap `body_text` (the plain relay body from build_relay_b2s) in
    flmsg's real blank-form envelope: `<flmsg>version`, `:hdr_fm:`,
    `:hdr_ed:`, `<blankform>`, `:mg:`. This is used ONLY for the file that
    gets PGP-signed -- what you actually sign is the FLMSG-wrapped form,
    not the bare AMP relay body. The plain/unsigned relay file stays
    header-free (previous request); this reintroduces the header just for
    the signing path."""
    call_up = call.upper()

    header = "<flmsg>%s\n" % flmsg_version
    header += lineout(":hdr_fm:", _header_timestamp(call_up))
    header += lineout(":hdr_ed:", _header_timestamp(call_up))
    header += "<blankform>\n"
    header += lineout(":mg:", "\n" + body_text)

    return header


def insert_sig_infix(filename: str, use_dot_sig: bool = True) -> str:
    """Given an output filename (already hash-prefixed for amp_relay mode,
    or the original name as-is for flmsg_form mode), return the name for
    its SIGNED counterpart. With use_dot_sig=True (default): inserts '.sig'
    right before the final extension -- 'name.sig.b2s'. With
    use_dot_sig=False: appends '_sig' before the extension instead --
    'name_sig.b2s' (matches the naming convention of real MAGNET example
    files)."""
    base, ext = os.path.splitext(filename)
    if use_dot_sig:
        return f"{base}.sig{ext}"
    return f"{base}_sig{ext}"


def normalize_to_unix_lf(text: str) -> str:
    """Force Unix LF line endings: CRLF -> LF, then any stray lone CR -> LF.
    Applied to every file this tool writes, unconditionally -- input files
    (like real flmsg/flamp saves from Windows-side tools) are frequently
    CRLF, and every output here must always be Unix LF regardless of what
    the source used."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_text_file_any_encoding(path: str) -> str:
    """Read a text file (report, .b2s, .k2s, whatever) robustly: try UTF-8
    first (with a BOM check), fall back to latin-1 (which never fails to
    decode, since every byte value is a valid latin-1 code point) so a
    stray non-UTF-8 byte in an old file doesn't crash the pass-through
    'sign existing FLMSG form' mode."""
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


# ===========================================================================
# pgp_sign.py -- optional PGP signing of the relay body
#
# Two interchangeable backends, both producing a standard RFC 4880 ASCII-
# armored clearsigned message ("-----BEGIN PGP SIGNED MESSAGE-----" /
# "Hash: <algo>" / body / "-----BEGIN PGP SIGNATURE-----" / ... ):
#
#   1. "gpg"  -- shells out to the system GnuPG binary (gpg/gpg2), if found
#      on PATH. This is the preferred/default backend: it needs NO Python
#      package installed at all (bypasses pgpy entirely) -- just GnuPG,
#      which most ham/EmComm operators already have for key management.
#      The private key is imported into a throwaway, per-signing temp
#      GNUPGHOME (deleted immediately after) so this never touches or
#      pollutes your real keyring.
#
#   2. "pgpy" -- the pure-Python 'pgpy' package (pip install pgpy). Used
#      automatically as a fallback ONLY if no gpg binary is found on PATH.
#
# Both default to SHA-512 for the signature digest (matching the "Hash:
# SHA512" line format), configurable via `hash_algo`.
# ===========================================================================

GPG_BINARY = shutil.which("gpg") or shutil.which("gpg2")

PGPY_AVAILABLE = False
PGPY_IMPORT_ERROR = None
try:
    import pgpy  # noqa: F401
    from pgpy.constants import HashAlgorithm as _PgpyHashAlgorithm
    PGPY_AVAILABLE = True
except Exception as e:  # noqa: BLE001
    PGPY_IMPORT_ERROR = f"{type(e).__name__}: {e}"

SIGN_BACKEND_AVAILABLE = bool(GPG_BINARY) or PGPY_AVAILABLE

HASH_ALGOS = ["SHA512", "SHA384", "SHA256"]  # SHA512 first/default per operational requirement


class PgpSignError(Exception):
    pass


# ---------------------------------------------------------------------------
# Backend 1: system gpg binary -- no Python package required
# ---------------------------------------------------------------------------

def _gpg_key_id_from_import(gnupg_home: str, key_path: str) -> str:
    """Import a private key file into an ephemeral GNUPGHOME, return the
    imported secret key's long key ID (for --local-user)."""
    imp = _run(
        [GPG_BINARY, "--homedir", gnupg_home, "--batch", "--yes",
         "--pinentry-mode", "loopback", "--import", key_path],
        capture_output=True, text=True,
    )
    if imp.returncode != 0:
        raise PgpSignError(f"gpg import failed: {imp.stderr.strip()}")

    lst = _run(
        [GPG_BINARY, "--homedir", gnupg_home, "--batch", "--list-secret-keys", "--with-colons"],
        capture_output=True, text=True,
    )
    for line in lst.stdout.splitlines():
        if line.startswith("sec:"):
            return line.split(":")[4]  # long key ID field
    raise PgpSignError("no secret key found in that file -- is it a PRIVATE key (not just a public key)?")


def sign_text_clearsign_gpg(content: str, key_path: str, passphrase: str = "", hash_algo: str = "SHA512") -> str:
    if not GPG_BINARY:
        raise PgpSignError("no gpg/gpg2 binary found on PATH")
    if not os.path.isfile(key_path):
        raise PgpSignError(f"key file not found: {key_path}")

    with tempfile.TemporaryDirectory(prefix="ampexpress_gnupg_") as gnupg_home:
        os.chmod(gnupg_home, 0o700)
        key_id = _gpg_key_id_from_import(gnupg_home, key_path)

        content_path = os.path.join(gnupg_home, "_content.txt")
        with open(content_path, "w", newline="\n") as f:
            f.write(content)

        sign_cmd = [
            GPG_BINARY, "--homedir", gnupg_home, "--batch", "--yes",
            "--pinentry-mode", "loopback",
            "--digest-algo", hash_algo,
            "--local-user", key_id,
            "--passphrase-fd", "0",
            "--clearsign", "--output", "-",
            content_path,
        ]
        result = _run(sign_cmd, input=passphrase, capture_output=True, text=True)
        if result.returncode != 0:
            raise PgpSignError(f"gpg signing failed (check passphrase): {result.stderr.strip()}")
        return result.stdout


def _gpg_key_info(key_path: str) -> str:
    """Best-effort human-readable summary of a key file, for the GUI log,
    without leaving anything imported anywhere permanent."""
    if not GPG_BINARY:
        raise PgpSignError("no gpg/gpg2 binary found on PATH")
    with tempfile.TemporaryDirectory(prefix="ampexpress_gnupg_") as gnupg_home:
        os.chmod(gnupg_home, 0o700)
        key_id = _gpg_key_id_from_import(gnupg_home, key_path)
        lst = _run(
            [GPG_BINARY, "--homedir", gnupg_home, "--batch", "--list-secret-keys"],
            capture_output=True, text=True,
        )
        uid_line = next((l.strip() for l in lst.stdout.splitlines() if l.strip().startswith("uid")), "")
        return f"key ID: {key_id}{'  ' + uid_line if uid_line else ''}"


# ---------------------------------------------------------------------------
# Backend 2: pgpy (pure Python) -- automatic fallback if gpg isn't on PATH
# ---------------------------------------------------------------------------

def _load_pgpy_key(key_path: str):
    if not PGPY_AVAILABLE:
        raise PgpSignError(f"pgpy is not installed ({PGPY_IMPORT_ERROR}). Run: pip install pgpy")
    if not os.path.isfile(key_path):
        raise PgpSignError(f"key file not found: {key_path}")
    try:
        key, _ = pgpy.PGPKey.from_file(key_path)
    except Exception as e:  # noqa: BLE001
        raise PgpSignError(f"could not parse PGP key file: {type(e).__name__}: {e}")
    return key


def sign_text_clearsign_pgpy(content: str, key_path: str, passphrase: str = "", hash_algo: str = "SHA512") -> str:
    key = _load_pgpy_key(key_path)
    hash_enum = getattr(_PgpyHashAlgorithm, hash_algo, _PgpyHashAlgorithm.SHA512)

    # RFC 4880 section 7.1: trailing spaces/tabs are not part of the signed
    # text. gpg strips them itself when hashing; pgpy hashes the text exactly
    # as given, so any line ending in a space or tab produced a signature
    # that real gpg reports as BAD. Strip them before signing.
    content = re.sub(r"[ \t]+$", "", content, flags=re.MULTILINE)

    def _do_sign():
        msg = pgpy.PGPMessage.new(content, cleartext=True)
        msg |= key.sign(msg, hash=hash_enum)
        return str(msg)

    if not key.is_unlocked and key.is_protected:
        try:
            with key.unlock(passphrase):
                return _do_sign()
        except PgpSignError:
            raise
        except Exception as e:  # noqa: BLE001
            raise PgpSignError(f"could not unlock/sign with key (check passphrase): {type(e).__name__}: {e}")
    else:
        try:
            return _do_sign()
        except Exception as e:  # noqa: BLE001
            raise PgpSignError(f"signing failed: {type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
# Dispatcher -- picks gpg if available (bypasses pgpy entirely), else pgpy
# ---------------------------------------------------------------------------

def load_pgp_key(key_path: str):
    """Validate/summarize a key file for the GUI's 'Load key...' step,
    without requiring a specific backend -- prefers gpg (no import needed
    to just describe the file), falls back to pgpy."""
    if GPG_BINARY:
        info = _gpg_key_info(key_path)

        class _KeySummary:
            def __init__(self, text):
                self.fingerprint = text
                self.userids = []
                self.is_protected = True  # unknown either way; passphrase field stays available
        return _KeySummary(info)
    return _load_pgpy_key(key_path)


def sign_text_clearsign(content: str, key_path: str, passphrase: str = "",
                         hash_algo: str = "SHA512", backend: str = "auto") -> str:
    """Clearsign `content` with the private key at `key_path`. Returns the
    full ASCII-armored clearsigned message text (original content + an
    embedded, verifiable PGP signature block) -- this IS the signed file's
    content, nothing else needs to be appended.

    backend: "auto" (gpg if on PATH, else pgpy), "gpg", or "pgpy"."""
    if backend == "gpg" or (backend == "auto" and GPG_BINARY):
        return sign_text_clearsign_gpg(content, key_path, passphrase, hash_algo)
    if backend == "pgpy" or (backend == "auto" and PGPY_AVAILABLE):
        return sign_text_clearsign_pgpy(content, key_path, passphrase, hash_algo)
    raise PgpSignError("no signing backend available -- install GnuPG (gpg), or run: pip install pgpy")




# ===========================================================================
# encode_file.py -- command-line entry point (plain AMP output)
#
# Standalone AMP-2 file encoder -- creates the same compressed, checksummed,
# block-split .amp text file that flamp would build for transmission,
# without needing fldigi or a radio.
#
# Usage:
#     python3 AmpExpress.py myfile.pdf --call N0CALL -o myfile.amp
#     python3 AmpExpress.py myfile.pdf --call N0CALL --base 128 --blocksize 128 --desc "Weekly net traffic"
# ===========================================================================

def _cli_main(argv):
    p = argparse.ArgumentParser(prog=APP_NAME,
                                description="Create an AMP-2 encoded file (flamp-compatible) without transmitting.")
    p.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    p.add_argument("input", help="File to encode")
    p.add_argument("--call", required=True, help="Your callsign (required)")
    p.add_argument("--callto", default="QST", help="Destination callsign/group (default: QST)")
    p.add_argument("--info", default="", help="Free-text info field")
    p.add_argument("--desc", default="", help="File description")
    p.add_argument("--blocksize", type=int, default=64, help="Block size in bytes, 16-2048 (default: 64)")
    p.add_argument("--base", type=int, choices=[64, 128, 256], default=64, help="Base-N encoding (default: 64)")
    p.add_argument("--no-compress", action="store_true", help="Disable LZMA compression")
    p.add_argument("--repeat", type=int, default=1, help="Repeat data blocks N times (default: 1)")
    p.add_argument("--header-repeat", type=int, default=1, help="Repeat header lines N times (default: 1)")
    p.add_argument("-o", "--output", help="Output file path (default: <input>.amp)")

    args = p.parse_args(argv)

    if not os.path.isfile(args.input):
        print(f"error: input file not found: {args.input}", file=sys.stderr)
        sys.exit(1)

    output_path = args.output or (args.input + ".amp")

    encoder = AmpEncoder(
        call=args.call,
        callto=args.callto,
        info=args.info,
        description=args.desc,
        blocksize=args.blocksize,
        base=args.base,
        compress=not args.no_compress,
        repeat=args.repeat,
        header_repeat=args.header_repeat,
    )

    text = normalize_to_unix_lf(encoder.encode_file(args.input))

    with open(output_path, "w", newline="\n") as f:
        f.write(text)

    in_size = os.path.getsize(args.input)
    out_size = os.path.getsize(output_path)
    print(f"Encoded {args.input} ({in_size} bytes) -> {output_path} ({out_size} bytes)")


# ===========================================================================
# gui.py -- drag-and-drop desktop shell for the AMP encoder
#
# Drag-and-drop requires the optional 'tkinterdnd2' package
# (pip install tkinterdnd2). If it isn't installed, the app still runs fine
# -- you just use the "Browse..." button instead of dragging files in.
#
# tkinter itself, and the tkinterdnd2 probe, are imported lazily inside
# _launch_gui() below so that running this file in CLI mode (or importing
# it purely for its encoder classes) never requires a display or tkinter.
# ===========================================================================

# ===========================================================================
# GUI settings persistence -- so the loaded key path and other preferences
# survive closing and reopening the app. Stored at ~/.ampexpress/settings.json.
# The passphrase is NEVER saved here, on principle -- only the key file PATH
# is remembered; the passphrase still has to be typed in each session.
# ===========================================================================

def _settings_path() -> str:
    config_dir = os.path.join(os.path.expanduser("~"), ".ampexpress")
    os.makedirs(config_dir, exist_ok=True)
    return os.path.join(config_dir, "settings.json")


def load_saved_settings() -> dict:
    path = _settings_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001 - corrupt/unreadable settings shouldn't crash the app
        return {}


def save_settings(settings: dict) -> None:
    try:
        with open(_settings_path(), "w") as f:
            json.dump(settings, f, indent=2)
    except Exception:  # noqa: BLE001 - best-effort; not worth surfacing an error for this
        pass


def _launch_gui():
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    DND_AVAILABLE = False
    DND_IMPORT_ERROR = None
    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD
        DND_AVAILABLE = True
    except Exception as e:  # noqa: BLE001 - tkinterdnd2 can fail in more ways than
        # plain ImportError (e.g. OSError if its bundled native tkdnd library
        # doesn't match the platform/architecture) -- catch broadly so the app
        # still falls back cleanly instead of crashing on import.
        DND_IMPORT_ERROR = f"{type(e).__name__}: {e}"

    BASE_ROOT = TkinterDnD.Tk if DND_AVAILABLE else tk.Tk

    # -- visual theme -----------------------------------------------------
    BG = "#f4f6f8"          # window background
    CARD_BG = "#ffffff"     # section/card background
    BORDER = "#dde3ea"      # card borders
    TEXT = "#1f2937"        # primary text
    SUBTEXT = "#6b7280"     # secondary/help text
    ACCENT = "#1f6f54"      # primary accent (buttons, focus)
    ACCENT_DARK = "#175943"
    WARN = "#a86a00"
    DROP_BG = "#eef1f5"
    DROP_BG_ACTIVE = "#d9f2e6"
    LOG_BG = "#12161a"
    LOG_FG = "#b9f6c8"
    FONT = "Segoe UI" if sys.platform.startswith("win") else ("Helvetica" if sys.platform == "darwin" else "DejaVu Sans")
    MONO = "Consolas" if sys.platform.startswith("win") else "Menlo" if sys.platform == "darwin" else "DejaVu Sans Mono"

    def _asset_path(name):
        """assets/<name> next to the script, or inside the PyInstaller bundle."""
        base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
        return os.path.join(base, "assets", name)

    class AmpEncoderApp(BASE_ROOT):
        def _set_window_icon(self):
            """Window / taskbar icon. Never fatal: a missing icon is just cosmetic."""
            try:
                if sys.platform.startswith("win"):
                    ico = _asset_path("AmpExpress.ico")
                    if os.path.isfile(ico):
                        self.iconbitmap(default=ico)
                        return
                png = _asset_path("AmpExpress.png")
                if os.path.isfile(png):
                    self._icon_img = tk.PhotoImage(file=png)   # keep a reference
                    self.iconphoto(True, self._icon_img)
            except Exception:  # noqa: BLE001
                pass

        def __init__(self):
            super().__init__()
            self.title(f"{APP_NAME} v{__version__} De K7RIE")
            self._set_window_icon()
            self.geometry("620x820")
            self.minsize(560, 700)
            self.configure(bg=BG)

            self._init_style()

            saved = load_saved_settings()

            self.input_path = tk.StringVar()
            self.call = tk.StringVar(value=saved.get("call", ""))
            self.blocksize = tk.IntVar(value=saved.get("blocksize", 64))
            self.base = tk.IntVar(value=saved.get("base", 64))
            self.compress = tk.BooleanVar(value=saved.get("compress", True))
            self.output_path = tk.StringVar(value=saved.get("output_path", ""))  # always a folder

            # -- PGP signing --
            self.sign_enabled = tk.BooleanVar(value=saved.get("sign_enabled", True))
            self.pgp_key_path = tk.StringVar(value=saved.get("pgp_key_path", ""))
            self.pgp_passphrase = tk.StringVar()  # never saved/restored -- typed fresh each session
            self.sig_infix = tk.BooleanVar(value=saved.get("sig_infix", True))  # True: name.sig.b2s, False: name_sig.b2s
            self.pgp_hash_algo = tk.StringVar(value=saved.get("pgp_hash_algo", "SHA512"))

            self._build_ui()
            self.protocol("WM_DELETE_WINDOW", self._on_close)

        # ------------------------------------------------------------------

        def _init_style(self):
            style = ttk.Style(self)
            try:
                style.theme_use("clam")
            except Exception:  # noqa: BLE001
                pass

            style.configure(".", background=BG, foreground=TEXT, font=(FONT, 10))
            style.configure("TFrame", background=BG)
            style.configure("Card.TFrame", background=CARD_BG)
            style.configure("TLabel", background=BG, foreground=TEXT)
            style.configure("Card.TLabel", background=CARD_BG, foreground=TEXT)
            style.configure("Sub.TLabel", background=BG, foreground=SUBTEXT, font=(FONT, 9))
            style.configure("CardSub.TLabel", background=CARD_BG, foreground=SUBTEXT, font=(FONT, 8))
            style.configure("Title.TLabel", background=BG, foreground=TEXT, font=(FONT, 15, "bold"))
            style.configure("Subtitle.TLabel", background=BG, foreground=SUBTEXT, font=(FONT, 9))

            style.configure("Card.TLabelframe", background=CARD_BG, bordercolor=BORDER, relief="solid", borderwidth=1)
            style.configure("Card.TLabelframe.Label", background=CARD_BG, foreground=TEXT, font=(FONT, 10, "bold"))

            style.configure("TEntry", fieldbackground="#ffffff", bordercolor=BORDER, padding=4)
            style.configure("TSpinbox", fieldbackground="#ffffff", bordercolor=BORDER, padding=4)
            style.configure("TCheckbutton", background=CARD_BG, foreground=TEXT)
            style.configure("TRadiobutton", background=CARD_BG, foreground=TEXT)
            style.configure("TMenubutton", background="#ffffff", foreground=TEXT)

            style.configure("Accent.TButton", background=ACCENT, foreground="white", font=(FONT, 11, "bold"), padding=10)
            style.map("Accent.TButton", background=[("active", ACCENT_DARK), ("disabled", "#a9b6b0")])

            style.configure("Secondary.TButton", background="#e7ebef", foreground=TEXT, padding=8)
            style.map("Secondary.TButton", background=[("active", "#d7dde3")])

            style.configure("Small.TButton", padding=4)

        def _card(self, parent, title=None):
            """A white bordered 'card' section, ttk.LabelFrame if titled."""
            if title:
                frame = ttk.LabelFrame(parent, text=title, style="Card.TLabelframe", padding=(12, 8))
            else:
                frame = ttk.Frame(parent, style="Card.TFrame", padding=12)
            return frame

        def _build_ui(self):
            outer = ttk.Frame(self, style="TFrame", padding=16)
            outer.pack(fill="both", expand=True)

            # --- header ------------------------------------------------------
            header = ttk.Frame(outer, style="TFrame")
            header.pack(fill="x", pady=(0, 12))
            ttk.Label(header, text=f"{APP_NAME}  v{__version__}", style="Title.TLabel").pack(anchor="w")
            ttk.Label(header, text="AMP relay builder + PGP signing for MagNet EmComm",
                      style="Subtitle.TLabel").pack(anchor="w")

            # --- drop zone / file picker --------------------------------------
            drop_frame = tk.Frame(outer, bg=DROP_BG, height=84, highlightthickness=1,
                                   highlightbackground=BORDER, highlightcolor=BORDER)
            drop_frame.pack(fill="x", pady=(0, 10))
            drop_frame.pack_propagate(False)

            self.drop_label = tk.Label(
                drop_frame,
                text=("Drag a file here, or click Browse..."
                      if DND_AVAILABLE else
                      "Click Browse... to choose a file   (install 'tkinterdnd2' for drag-and-drop)"),
                bg=DROP_BG, fg=SUBTEXT, font=(FONT, 11), justify="center",
            )
            self.drop_label.pack(expand=True, fill="both")
            self._drop_frame = drop_frame

            self.dnd_registered = False
            self.dnd_register_error = None
            if DND_AVAILABLE:
                try:
                    for widget in (drop_frame, self.drop_label):
                        widget.drop_target_register(DND_FILES)
                        widget.dnd_bind("<<Drop>>", self._on_drop)
                        widget.dnd_bind("<<DropEnter>>", self._on_drop_enter)
                        widget.dnd_bind("<<DropLeave>>", self._on_drop_leave)
                    self.dnd_registered = True
                except Exception as e:  # noqa: BLE001 - want this visible, not a crash
                    self.dnd_register_error = f"{type(e).__name__}: {e}"

            picker_row = ttk.Frame(outer, style="TFrame")
            picker_row.pack(fill="x", pady=(0, 4))
            ttk.Button(picker_row, text="Browse...", style="Secondary.TButton", command=self._on_browse).pack(side="left")
            self.file_label = ttk.Label(picker_row, text="No file selected", style="Sub.TLabel")
            self.file_label.pack(side="left", padx=(10, 0))

            # --- settings card -------------------------------------------------
            settings_card = self._card(outer, "Encode Settings")
            settings_card.pack(fill="x", pady=(12, 10))
            settings_card.columnconfigure(1, weight=1)

            row = [0]

            def add_row(label, widget):
                r = row[0]
                ttk.Label(settings_card, text=label, style="Card.TLabel").grid(row=r, column=0, sticky="w", pady=4, padx=(0, 10))
                widget.grid(row=r, column=1, sticky="ew", pady=4)
                row[0] += 1

            self.call_entry = ttk.Entry(settings_card, textvariable=self.call)
            add_row("Callsign*", self.call_entry)

            self.blocksize_spin = ttk.Spinbox(settings_card, from_=16, to=2048, increment=16, textvariable=self.blocksize)
            add_row("Block size", self.blocksize_spin)

            self.base_frame = ttk.Frame(settings_card, style="Card.TFrame")
            for val in (64, 128, 256):
                ttk.Radiobutton(self.base_frame, text=f"base{val}", variable=self.base, value=val).pack(side="left", padx=(0, 14))
            add_row("Encoding", self.base_frame)

            self.compress_check = ttk.Checkbutton(settings_card, variable=self.compress, text="Compress with LZMA")
            add_row("Compress", self.compress_check)

            out_frame = ttk.Frame(settings_card, style="Card.TFrame")
            out_frame.columnconfigure(0, weight=1)
            ttk.Entry(out_frame, textvariable=self.output_path).grid(row=0, column=0, sticky="ew")
            ttk.Button(out_frame, text="Choose...", style="Small.TButton", command=self._on_choose_output).grid(row=0, column=1, padx=(6, 0))
            add_row("Output folder", out_frame)

            # --- PGP signing card ----------------------------------------------
            backend_label = f"gpg  ({GPG_BINARY})" if GPG_BINARY else ("pgpy (Python package)" if PGPY_AVAILABLE else "none available")
            sign_card = self._card(outer, "PGP Signing")
            sign_card.pack(fill="x", pady=(0, 10))
            sign_card.columnconfigure(1, weight=1)

            self.sign_check = ttk.Checkbutton(
                sign_card, text="Sign the loaded file directly with a PGP key", variable=self.sign_enabled,
                command=self._on_sign_toggle,
            )
            self.sign_check.grid(row=0, column=0, columnspan=3, sticky="w", pady=(2, 2))
            if not SIGN_BACKEND_AVAILABLE:
                self.sign_check.config(state="disabled")

            ttk.Label(sign_card, text=f"backend: {backend_label}", style="CardSub.TLabel").grid(
                row=1, column=0, columnspan=3, sticky="w", pady=(0, 6))

            ttk.Label(sign_card, text="Private key", style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=3, padx=(0, 10))
            key_row = ttk.Frame(sign_card, style="Card.TFrame")
            key_row.columnconfigure(0, weight=1)
            self.pgp_key_entry = ttk.Entry(key_row, textvariable=self.pgp_key_path, state="disabled")
            self.pgp_key_entry.grid(row=0, column=0, sticky="ew")
            self.pgp_key_btn = ttk.Button(key_row, text="Load key...", style="Small.TButton", command=self._on_load_pgp_key, state="disabled")
            self.pgp_key_btn.grid(row=0, column=1, padx=(6, 0))
            key_row.grid(row=2, column=1, sticky="ew", pady=3)

            ttk.Label(sign_card, text="Passphrase", style="Card.TLabel").grid(row=3, column=0, sticky="w", pady=3, padx=(0, 10))
            self.pgp_pass_entry = ttk.Entry(sign_card, textvariable=self.pgp_passphrase, show="*", state="disabled")
            self.pgp_pass_entry.grid(row=3, column=1, sticky="ew", pady=3)

            ttk.Label(sign_card, text="Hash algorithm", style="Card.TLabel").grid(row=4, column=0, sticky="w", pady=3, padx=(0, 10))
            self.pgp_hash_menu = ttk.OptionMenu(sign_card, self.pgp_hash_algo, self.pgp_hash_algo.get(), *HASH_ALGOS)
            self.pgp_hash_menu.config(state="disabled", width=10)
            self.pgp_hash_menu.grid(row=4, column=1, sticky="w", pady=3)

            self.sig_infix_check = ttk.Checkbutton(
                sign_card, text="Insert \".sig\" before extension  (on: name.sig.b2s / off: name_sig.b2s)",
                variable=self.sig_infix, state="disabled",
            )
            self.sig_infix_check.grid(row=5, column=0, columnspan=3, sticky="w", pady=(4, 2))

            if not SIGN_BACKEND_AVAILABLE:
                ttk.Label(
                    sign_card,
                    text="No signing backend found. Install GnuPG (recommended, no pip needed), or run: pip install pgpy",
                    style="CardSub.TLabel", foreground=WARN, wraplength=520, justify="left",
                ).grid(row=6, column=0, columnspan=3, sticky="w", pady=(2, 2))

            # --- action buttons ------------------------------------------------
            action_frame = ttk.Frame(outer, style="TFrame")
            action_frame.pack(fill="x", pady=(2, 10))

            self.encode_btn = ttk.Button(action_frame, text="Encode", style="Accent.TButton", command=self._on_encode)
            self.encode_btn.pack(side="left", fill="x", expand=True, padx=(0, 6), ipady=4)

            self.validate_btn = ttk.Button(action_frame, text="Validate relay output", style="Secondary.TButton",
                                            command=self._on_validate, state="disabled")
            self.validate_btn.pack(side="left", fill="x", expand=True, padx=(6, 0), ipady=4)

            # --- log / status area ------------------------------------------------
            ttk.Label(outer, text="Log", style="Sub.TLabel").pack(fill="x")
            log_frame = tk.Frame(outer, bg=LOG_BG, highlightthickness=1, highlightbackground=BORDER)
            log_frame.pack(fill="both", expand=True, pady=(4, 0))
            self.log = tk.Text(log_frame, height=14, wrap="word", state="disabled", bg=LOG_BG, fg=LOG_FG,
                                font=(MONO, 10), relief="flat", padx=8, pady=6)
            scrollbar = ttk.Scrollbar(log_frame, command=self.log.yview)
            self.log.configure(yscrollcommand=scrollbar.set)
            self.log.pack(side="left", fill="both", expand=True)
            scrollbar.pack(side="right", fill="y")

            self._on_sign_toggle()  # sync PGP fields to the default sign_enabled=True state
            self._log_dnd_diagnostics()

        def _log_dnd_diagnostics(self):
            import platform
            self._log(f"Platform: {platform.system()} {platform.release()} | Python {platform.python_version()}")
            if not DND_AVAILABLE:
                self._log(f"Drag-and-drop: tkinterdnd2 not available ({DND_IMPORT_ERROR}). "
                           f"Run: pip install tkinterdnd2", error=True)
            elif not self.dnd_registered:
                self._log(f"Drag-and-drop: tkinterdnd2 imported OK, but drop-target registration "
                           f"failed: {self.dnd_register_error}", error=True)
            else:
                self._log("Drag-and-drop: registered OK. If dropping still doesn't work, "
                           "the drop zone should highlight when you drag a file over it -- "
                           "if it doesn't highlight at all, the OS isn't delivering the drag event "
                           "to this window (see troubleshooting notes).")

        # ------------------------------------------------------------------
        # logging helper

        def _log(self, msg: str, error: bool = False):
            self.log.configure(state="normal")
            tag = "err" if error else "ok"
            self.log.tag_configure("err", foreground="#ff8a8a")
            self.log.tag_configure("ok", foreground=LOG_FG)
            self.log.insert("end", msg + "\n", tag)
            self.log.see("end")
            self.log.configure(state="disabled")

        # ------------------------------------------------------------------
        # file selection

        def _set_input_file(self, path: str):
            self.input_path.set(path)
            self.file_label.config(text=path)
            self.validate_btn.config(state="disabled")
            self.output_path.set(os.path.dirname(path) or ".")
            self._log(f"Selected file: {path}")

        def _on_drop_enter(self, event):
            self._drop_frame.config(bg=DROP_BG_ACTIVE)
            self.drop_label.config(bg=DROP_BG_ACTIVE)

        def _on_drop_leave(self, event):
            self._drop_frame.config(bg=DROP_BG)
            self.drop_label.config(bg=DROP_BG)

        def _on_drop(self, event):
            self._on_drop_leave(event)
            # event.data may contain multiple space-separated, brace-wrapped paths
            raw = event.data
            self._log(f"Drop event received, raw data: {raw!r}")
            path = self.tk.splitlist(raw)[0] if raw else ""
            path = path.strip("{}")
            if path:
                self._set_input_file(path)
            else:
                self._log("Drop event fired but no usable path was extracted.", error=True)

        def _on_browse(self):
            path = filedialog.askopenfilename(
                title="Choose a file to encode",
                filetypes=[("flmsg forms", "*.b2s *.k2s"), ("All files", "*.*")],
            )
            if path:
                self._set_input_file(path)

        def _on_sign_toggle(self):
            state = "normal" if (self.sign_enabled.get() and SIGN_BACKEND_AVAILABLE) else "disabled"
            self.pgp_key_entry.config(state=state)
            self.pgp_key_btn.config(state=state)
            self.pgp_pass_entry.config(state=state)
            self.pgp_hash_menu.config(state=state)
            self.sig_infix_check.config(state=state)

        def _on_load_pgp_key(self):
            path = filedialog.askopenfilename(
                title="Choose a PGP private key file",
                filetypes=[("PGP keys", "*.asc *.pgp *.gpg *.key"), ("All files", "*.*")],
            )
            if not path:
                return
            self.pgp_key_path.set(path)
            try:
                key = load_pgp_key(path)
                fp = getattr(key, "fingerprint", None)
                uids = list(getattr(key, "userids", []))
                uid_str = f", uid: {uids[0]}" if uids else ""
                protected = " (passphrase required)" if key.is_protected else " (no passphrase)"
                self._log(f"Loaded PGP key: {path}\n  fingerprint: {fp}{uid_str}{protected}")
            except PgpSignError as e:
                self._log(f"Could not load PGP key: {e}", error=True)
                messagebox.showerror("PGP key error", str(e))

        def _on_choose_output(self):
            path = filedialog.askdirectory(title="Choose output folder")
            if path:
                self.output_path.set(path)

        def _on_close(self):
            try:
                save_settings({
                    "call": self.call.get().strip(),
                    "blocksize": int(self.blocksize.get()),
                    "base": int(self.base.get()),
                    "compress": bool(self.compress.get()),
                    "output_path": self.output_path.get().strip(),
                    "sign_enabled": bool(self.sign_enabled.get()),
                    "pgp_key_path": self.pgp_key_path.get().strip(),
                    "sig_infix": bool(self.sig_infix.get()),
                    "pgp_hash_algo": self.pgp_hash_algo.get(),
                    # pgp_passphrase deliberately NEVER saved.
                })
            except Exception:  # noqa: BLE001 - never block closing over a bad field value
                pass
            self.destroy()

        # ------------------------------------------------------------------
        # encode / validate

        def _on_encode(self):
            input_path = self.input_path.get()
            if not input_path:
                messagebox.showwarning("No file", "Choose a file to encode first.")
                return
            if not os.path.isfile(input_path):
                messagebox.showerror("File not found", f"Can't find:\n{input_path}")
                return
            if not self.call.get().strip():
                messagebox.showwarning("Callsign required", "Enter your callsign before encoding.")
                return
            output_path = self.output_path.get().strip()
            if not output_path:
                messagebox.showwarning("No output path", "Choose an output folder.")
                return
            if not os.path.isdir(output_path):
                messagebox.showwarning("Output folder required", f"Not a folder:\n{output_path}")
                return
            if self.sign_enabled.get():
                if not SIGN_BACKEND_AVAILABLE:
                    messagebox.showerror("No signing backend", "No gpg binary found and pgpy is not installed.\nInstall GnuPG, or run: pip install pgpy")
                    return
                if not self.pgp_key_path.get().strip():
                    messagebox.showwarning("No PGP key", "Load a PGP private key first, or turn off signing.")
                    return

            self.encode_btn.config(state="disabled", text="Encoding...")
            threading.Thread(target=self._do_encode, args=(input_path, output_path), daemon=True).start()

        def _do_encode(self, input_path, output_path):
            try:
                written = []  # list of (path, size)

                if self.sign_enabled.get():
                    # Sign the RAW ORIGINAL loaded file directly (Unix-LF
                    # normalized) -- not a relay body, no extra envelope, no
                    # redundant plain copy of the original (you already have
                    # it). Named "<original name><.sig/_sig><ext>", no hash
                    # prefix.
                    original_normalized = normalize_to_unix_lf(read_text_file_any_encoding(input_path))
                    signed_text = sign_text_clearsign(
                        original_normalized,
                        key_path=self.pgp_key_path.get().strip(),
                        passphrase=self.pgp_passphrase.get(),
                        hash_algo=self.pgp_hash_algo.get(),
                    )
                    signed_text = normalize_to_unix_lf(signed_text)
                    signed_filename = insert_sig_infix(os.path.basename(input_path), use_dot_sig=bool(self.sig_infix.get()))
                    signed_output_path = os.path.join(output_path, signed_filename)
                    with open(signed_output_path, "w", newline="\n") as f:
                        f.write(signed_text)
                    written.append((signed_output_path, os.path.getsize(signed_output_path)))

                    # The ONE relay flamp file is built FROM that signed
                    # .sig.b2s file -- not from the plain original -- so the
                    # authenticated/signed content is what actually goes out
                    # over the air.
                    relay_source_path = signed_output_path
                else:
                    # No signing: nothing to sign from, so the relay is built
                    # from the plain original instead -- still exactly one
                    # relay file either way.
                    relay_source_path = input_path

                out_filename, relay_content = build_relay_b2s(
                    relay_source_path,
                    call=self.call.get().strip(),
                    blocksize=int(self.blocksize.get()),
                    base=int(self.base.get()),
                    compress=bool(self.compress.get()),
                )
                relay_content = normalize_to_unix_lf(relay_content)
                relay_output_path = os.path.join(output_path, out_filename)
                with open(relay_output_path, "w", newline="\n") as f:
                    f.write(relay_content)
                written.append((relay_output_path, os.path.getsize(relay_output_path)))

                in_size = os.path.getsize(input_path)
                self.after(0, self._encode_done, input_path, written, in_size, None)
            except Exception as e:  # noqa: BLE001 - surfaced to the user deliberately
                tb = traceback.format_exc()
                self.after(0, self._encode_done, input_path, [], None, (e, tb))

        def _encode_done(self, input_path, written, in_size, error):
            self.encode_btn.config(state="normal", text="Encode")
            if error:
                e, tb = error
                self._log(f"ERROR encoding {input_path}:\n{tb}", error=True)
                messagebox.showerror("Encoding failed", f"{type(e).__name__}: {e}\n\nSee the log for full details.")
                return

            lines = [f"Encoded OK: {input_path} ({in_size} bytes)"]
            for path, size in written:
                lines.append(f"  -> {path} ({size} bytes)")
            self._log("\n".join(lines))

            self.validate_btn.config(state="normal")
            # Validate checks the AMP relay file (always the LAST entry written;
            # with signing on, the first entry is the .sig clearsigned file).
            # The relay encodes the file it was built from: the signed .sig
            # file when signing, otherwise the original input.
            self._last_output = written[-1][0]
            self._last_input = written[0][0] if len(written) > 1 else input_path
            summary = "\n".join(f"{p}  ({s} bytes)" for p, s in written)
            messagebox.showinfo("Done", f"Encoded successfully:\n\n{summary}")

        def _on_validate(self):
            output_path = getattr(self, "_last_output", None) or self.output_path.get()
            input_path = getattr(self, "_last_input", None) or self.input_path.get()
            if not output_path or not os.path.isfile(output_path):
                messagebox.showwarning("Nothing to validate", "Encode a file first.")
                return

            self._log(f"Validating {output_path} ...")
            try:
                with open(output_path, "r") as f:
                    stream = f.read()
                decoded = decode_stream(stream)
                if input_path and os.path.isfile(input_path):
                    with open(input_path, "rb") as f:
                        original = f.read()
                    if decoded == original:
                        self._log("VALIDATION PASSED: decoded content matches the original file exactly.")
                        messagebox.showinfo("Validation passed", "The encoded file decodes back to an exact match of the original.")
                    else:
                        self._log(
                            f"VALIDATION FAILED: decoded {len(decoded)} bytes, original is {len(original)} bytes, content differs.",
                            error=True,
                        )
                        messagebox.showerror("Validation failed", "Decoded content does NOT match the original file. See log.")
                else:
                    self._log(f"Stream parses and checksums OK ({len(decoded)} bytes recovered). Original file not available to compare.")
            except AmpDecodeError as e:
                self._log(f"VALIDATION FAILED: {e}", error=True)
                messagebox.showerror("Validation failed", f"{e}\n\nSee the log for details.")
            except Exception as e:  # noqa: BLE001
                tb = traceback.format_exc()
                self._log(f"VALIDATION ERROR:\n{tb}", error=True)
                messagebox.showerror("Validation error", f"{type(e).__name__}: {e}\n\nSee the log for full details.")

    app = AmpEncoderApp()
    app.mainloop()


# ===========================================================================
# Entry point
#
# No arguments -> launch the GUI (same as the old `python3 gui.py`).
# Any arguments -> behave exactly like the old `python3 encode_file.py ...`
# command-line tool.
# ===========================================================================

def main():
    if len(sys.argv) > 1:
        _cli_main(sys.argv[1:])
    else:
        _launch_gui()


if __name__ == "__main__":
    main()

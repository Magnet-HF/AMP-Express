#!/usr/bin/env python3
"""
Self-test for AmpExpress and its installer.  Run:   python test_ampexpress.py

Needs nothing but Python. The PGP signing tests are skipped automatically if
gpg is not installed (and the pgpy ones if pgpy is not).
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path

HERE = Path(__file__).resolve().parent
warnings.simplefilter("ignore")


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


amp = _load("AmpExpress", "AmpExpress.py")
installer = _load("install", "install.py")


class CoreTests(unittest.TestCase):
    def test_version_and_name(self):
        self.assertEqual(amp.APP_NAME, "AmpExpress")
        self.assertRegex(amp.__version__, r"^\d+\.\d+\.\d+$")
        self.assertEqual(installer.read_app_version(), amp.__version__)

    def test_crc16_known_vector(self):
        self.assertEqual(amp.crc16(b"123456789"), "4B37")   # CRC-16/MODBUS check value

    def test_base_codecs_roundtrip(self):
        data = bytes([0x3A, 0x00, 0x01, 0x0A, 0x0D, 0x5E, 0x7F, 0xFF, 0x41]) + os.urandom(300)
        for enc, dec in ((amp.encode_base64, amp.decode_base64),
                         (amp.encode_base128, amp.decode_base128),
                         (amp.encode_base256, amp.decode_base256)):
            self.assertEqual(dec(enc(data)), data, enc.__name__)

    def test_compress_roundtrip(self):
        data = b"AMATEUR RADIO " * 200
        packed = amp.compress_maybe(data)
        self.assertTrue(packed.startswith(amp.LZMA_STR))
        self.assertEqual(amp.decompress_maybe(packed), data)

    def test_amp_stream_roundtrip_all_settings(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "sample.txt"
            payloads = {"text": b"Net traffic line\n" * 40, "binary": os.urandom(1500)}
            for label, content in payloads.items():
                src.write_bytes(content)
                for blocksize in (16, 64, 256):
                    for base in (64, 128, 256):
                        for compress in (True, False):
                            enc = amp.AmpEncoder(call="N0CALL", blocksize=blocksize,
                                                 base=base, compress=compress)
                            stream = enc.encode_file(str(src))
                            self.assertEqual(
                                amp.decode_stream(stream), content,
                                f"{label} bs={blocksize} base={base} compress={compress}")

    def test_relay_name_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "REPORT-TEST.b2s"
            src.write_bytes(b"Test report body\nsecond line\n" * 30)
            name, body = amp.build_relay_b2s(str(src), call="N0CALL")
            self.assertRegex(name, r"^[0-9A-F]{4}_REPORT-TEST\.b2s$")
            self.assertEqual(amp.decode_stream(body), src.read_bytes())

    def test_cli_version_and_encode(self):
        out = subprocess.run([sys.executable, str(HERE / "AmpExpress.py"), "--version"],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0)
        self.assertIn(f"AmpExpress {amp.__version__}", out.stdout)
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "in.txt", Path(d) / "out.amp"
            src.write_bytes(b"cli test\n" * 20)
            r = subprocess.run([sys.executable, str(HERE / "AmpExpress.py"),
                                str(src), "--call", "N0CALL", "-o", str(dst)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(amp.decode_stream(dst.read_text()), src.read_bytes())


class InstallerTests(unittest.TestCase):
    def test_parse_requirements(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.txt"
            p.write_text("# comment\n\nfoo>=1.0   # inline\nBar_Baz==2 ; python_version < \"3.0\"\n"
                         "-r other.txt\n", encoding="utf-8")
            installer.WARNINGS.clear()
            reqs = installer.parse_requirements(p)
            self.assertEqual([r.name for r in reqs], ["foo", "bar-baz"])
            self.assertEqual(reqs[0].spec, "foo>=1.0")
            self.assertTrue(reqs[0].applies())
            self.assertFalse(reqs[1].applies())          # marker excludes this Python
            self.assertTrue(any("-r other.txt" in w for w in installer.WARNINGS))

    def test_shipped_requirements_parse(self):
        names = [r.name for r in installer.parse_requirements(HERE / "requirements.txt")]
        self.assertIn("tkinterdnd2", names)
        self.assertIn("pgpy", names)
        self.assertEqual([r.name for r in installer.parse_requirements(HERE / "requirements-build.txt")],
                         ["pyinstaller"])

    def test_pgpy_skipped_on_python_313_plus(self):
        pgpy = next(r for r in installer.parse_requirements(HERE / "requirements.txt") if r.name == "pgpy")
        self.assertEqual(pgpy.applies(), sys.version_info < (3, 13))

    def test_shortcut_script_quoting(self):
        self.assertEqual(installer.ps_quote("O'Brien"), "'O''Brien'")
        s = installer.shortcut_script(r"C:\Users\O'Brien\AppData\Local\AmpExpress\AmpExpress.exe", "2.0.1")
        self.assertIn("GetFolderPath('Desktop')", s)            # honours OneDrive-redirected desktops
        self.assertIn(r"'C:\Users\O''Brien\AppData\Local\AmpExpress\AmpExpress.exe'", s)
        self.assertIn("'AmpExpress.lnk'", s)

    def test_icon_files_exist(self):
        ico = HERE / "assets" / "AmpExpress.ico"
        self.assertTrue(ico.is_file() and (HERE / "assets" / "AmpExpress.png").is_file())
        self.assertEqual(ico.read_bytes()[:4], b"\x00\x00\x01\x00")      # valid ICO header

    def test_windows_batch_python_autoinstall(self):
        import re
        text = (HERE / "install_windows.bat").read_bytes().decode("ascii")
        labels = set(re.findall(r"^:(\w+)", text, re.M))
        gotos = set(re.findall(r"goto :(\w+)", text, re.I))
        self.assertFalse(gotos - labels, "goto to a label that does not exist")
        for needle in ("python.org/ftp/python", "InstallAllUsers=1", "PrependPath=1",
                       "-Verb RunAs", "Get-AuthenticodeSignature", "Python Software Foundation",
                       "choice /c YN"):
            self.assertIn(needle, text)

    def test_windows_batch_file_is_safe(self):
        raw = (HERE / "install_windows.bat").read_bytes()
        raw.decode("ascii")                                      # no non-ASCII characters
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), "bare LF line ending")
        text = raw.decode("ascii")
        self.assertIn("install.py --build-exe --shortcut", text)
        self.assertIn('cd /d "%~dp0"', text)                    # works when double-clicked / path has spaces


@unittest.skipUnless(shutil.which("gpg"), "gpg not installed")
class SigningTests(unittest.TestCase):
    """Sign with a throwaway key and have real gpg verify each signature."""

    @classmethod
    def setUpClass(cls):
        # short path: gpg-agent's socket path has a length limit
        cls.tmp = tempfile.mkdtemp(prefix="ae", dir="/tmp" if os.path.isdir("/tmp") else None)
        cls.home = os.path.join(cls.tmp, "h")
        os.mkdir(cls.home, 0o700)
        base = ["gpg", "--homedir", cls.home, "--batch", "--pinentry-mode", "loopback",
                "--passphrase", "test-pass-123"]
        r = subprocess.run(base + ["--quick-generate-key", "AmpExpress Test <t@example.invalid>",
                                   "rsa2048", "sign", "never"], capture_output=True, text=True)
        if r.returncode != 0:
            raise unittest.SkipTest("could not create a test key (gpg-agent unavailable): " + r.stderr[-120:])
        cls.secret = os.path.join(cls.tmp, "secret.asc")
        cls.public = os.path.join(cls.tmp, "public.asc")
        with open(cls.secret, "wb") as f:
            f.write(subprocess.run(base + ["--armor", "--export-secret-keys"], capture_output=True).stdout)
        with open(cls.public, "wb") as f:
            f.write(subprocess.run(["gpg", "--homedir", cls.home, "--armor", "--export"],
                                   capture_output=True).stdout)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _verifies(self, signed_text):
        vh = os.path.join(self.tmp, "v")
        shutil.rmtree(vh, ignore_errors=True)
        os.mkdir(vh, 0o700)
        subprocess.run(["gpg", "--homedir", vh, "--batch", "--import", self.public], capture_output=True)
        path = os.path.join(self.tmp, "signed.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(signed_text)
        r = subprocess.run(["gpg", "--homedir", vh, "--batch", "--verify", path],
                           capture_output=True, text=True)
        return "Good signature" in r.stderr

    CASES = {
        "plain": "Line one\nLine two\n",
        "trailing_space": "Line one \nLine two\t\nLine three\n",
        "dash_bullets": "Header\n- bullet\n-----\nend\n",
        "blank_lines": "A\n\n\nB\n",
        "no_final_newline": "A\nB",
    }

    def test_gpg_backend(self):
        for name, text in self.CASES.items():
            signed = amp.sign_text_clearsign(text, self.secret, "test-pass-123", backend="gpg")
            self.assertTrue(self._verifies(signed), f"gpg backend: {name}")

    @unittest.skipUnless(amp.PGPY_AVAILABLE, "pgpy not installed")
    def test_pgpy_backend(self):
        for name, text in self.CASES.items():
            signed = amp.sign_text_clearsign(text, self.secret, "test-pass-123", backend="pgpy")
            self.assertTrue(self._verifies(signed), f"pgpy backend: {name}")

    def test_signed_then_relay_roundtrip(self):
        """GUI flow with signing on: sign the file, build the relay FROM the signed
        file, and the relay must decode back to the signed file (what Validate checks)."""
        signed = amp.sign_text_clearsign("Report line\nsecond \n", self.secret, "test-pass-123", backend="gpg")
        signed = amp.normalize_to_unix_lf(signed)
        sp = os.path.join(self.tmp, "REPORT.sig.b2s")
        with open(sp, "w", newline="\n") as f:
            f.write(signed)
        name, body = amp.build_relay_b2s(sp, call="N0CALL")
        self.assertEqual(amp.decode_stream(body), open(sp, "rb").read())
        self.assertTrue(name.endswith("_REPORT.sig.b2s"))
        # decoding the signed file itself (the old Validate bug) must NOT be treated as a relay
        with self.assertRaises(amp.AmpDecodeError):
            amp.decode_stream(signed)

    def test_wrong_passphrase_rejected(self):
        with self.assertRaises(amp.PgpSignError):
            amp.sign_text_clearsign("x\n", self.secret, "WRONG", backend="gpg")


if __name__ == "__main__":
    unittest.main(verbosity=2)

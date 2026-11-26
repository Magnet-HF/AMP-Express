#!/usr/bin/env python3
"""
AmpExpress installer
====================

Reads requirements.txt (and, for --build-exe, requirements-build.txt) and
installs everything AmpExpress can use, then reports what is ready.

    python install.py                 install the extras in requirements.txt
    python install.py --check         only report what is / isn't installed
    python install.py --build-exe     also build a standalone AmpExpress program
                                      (needs PyInstaller; installed for you)
    python install.py --build-exe --shortcut
                                      ...and put a desktop shortcut to it
                                      (Windows)

On Windows you normally don't run this by hand: double-click
install_windows.bat, which finds Python and runs the line above.

Linux note: Debian / Ubuntu / Raspberry Pi OS refuse `pip install` into the
system Python ("externally-managed-environment"). When that is the case this
script creates a private ".venv" folder next to AmpExpress.py, installs
there, and writes run_ampexpress.sh so you can start the program.

Exit status: 0 = finished (warnings are possible), 1 = something essential
failed.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

# Never crash on a console that can't print a character.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except Exception:  # noqa: BLE001
        pass

HERE = Path(__file__).resolve().parent
APP_NAME = "AmpExpress"
APP_SCRIPT = HERE / "AmpExpress.py"
RUNTIME_REQS = HERE / "requirements.txt"
BUILD_REQS = HERE / "requirements-build.txt"
VENV_DIR = HERE / ".venv"
BUILD_DIR = HERE / "build"
MIN_PYTHON = (3, 9)
IS_WINDOWS = sys.platform.startswith("win")

# distribution name (lower case, '-' not '_')  ->  (import name, what it is for)
PACKAGE_INFO = {
    "tkinterdnd2": ("tkinterdnd2", "drag-and-drop of files onto the window"),
    "pgpy": ("pgpy", "PGP signing when GnuPG is not installed"),
    "pyinstaller": ("PyInstaller", "building the standalone program"),
}

WARNINGS = []   # collected so the summary can repeat them
FAILURES = []


# ---------------------------------------------------------------------------
# output helpers (plain ASCII so any Windows console can show them)
# ---------------------------------------------------------------------------

def say(tag, msg):
    print(f"[{tag:^4}] {msg}", flush=True)


def ok(msg):
    say("OK", msg)


def info(msg):
    say("..", msg)


def warn(msg):
    WARNINGS.append(msg)
    say("WARN", msg)


def fail(msg):
    FAILURES.append(msg)
    say("FAIL", msg)


def heading(text):
    print(f"\n=== {text} ===", flush=True)


# ---------------------------------------------------------------------------
# requirements.txt handling
# ---------------------------------------------------------------------------

class Requirement:
    def __init__(self, spec, name, marker):
        self.spec = spec        # full line, exactly what pip should receive
        self.name = name        # normalised distribution name
        self.marker = marker    # text after ';' or None

    def applies(self):
        """False when an environment marker (e.g. python_version < "3.13")
        rules this requirement out on this Python."""
        if not self.marker:
            return True
        for modname in ("packaging.markers", "pip._vendor.packaging.markers"):
            try:
                module = __import__(modname, fromlist=["Marker"])
            except ImportError:
                continue
            try:
                return bool(module.Marker(self.marker).evaluate())
            except Exception:  # noqa: BLE001 - unparseable: let pip decide
                return True
        return True


_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")


def parse_requirements(path):
    """Return the Requirement objects in a requirements file. Blank lines,
    comments and pip options (lines starting with '-') are ignored."""
    reqs = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.split(" #", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("-"):
            warn(f"{Path(path).name}: ignoring pip option line: {line}")
            continue
        m = _NAME_RE.match(line)
        if not m:
            warn(f"{Path(path).name}: could not understand line: {line}")
            continue
        marker = line.split(";", 1)[1].strip() if ";" in line else None
        name = re.sub(r"[-_.]+", "-", m.group(1)).lower()
        reqs.append(Requirement(line, name, marker))
    return reqs


def read_app_version():
    try:
        text = APP_SCRIPT.read_text(encoding="utf-8")
    except OSError:
        return "unknown"
    m = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
    return m.group(1) if m else "unknown"


# ---------------------------------------------------------------------------
# environment checks
# ---------------------------------------------------------------------------

def run(cmd, **kw):
    """subprocess.run capturing text output, never raising on failure."""
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("errors", "replace")
    return subprocess.run([str(c) for c in cmd], **kw)


def can_import(python, module):
    r = run([python, "-c", f"import {module}"])
    return r.returncode == 0, (r.stderr or "").strip().splitlines()[-1:] or [""]


def check_python():
    v = sys.version_info
    ver = f"{v.major}.{v.minor}.{v.micro}"
    if (v.major, v.minor) < MIN_PYTHON:
        fail(f"Python {ver} is too old; AmpExpress needs {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer.")
        return False
    ok(f"Python {ver} ({sys.executable})")
    if (v.major, v.minor) >= (3, 13):
        info("Python 3.13+: the pgpy package cannot run here, so PGP signing needs GnuPG "
             "(Gpg4win on Windows).")
    if (v.major, v.minor) >= (3, 14):
        info("Python 3.14 is very new; if tkinterdnd2 fails to install, use Python 3.11-3.13.")
    return True


def check_tkinter():
    good, err = can_import(sys.executable, "tkinter")
    if good:
        ok("tkinter (the window toolkit) is available")
        return True
    fail("tkinter is missing, so the AmpExpress window cannot open. " + (
        "Install it with:  sudo apt install python3-tk" if sys.platform.startswith("linux") else
        "Re-run the Python installer, choose Modify, and tick 'tcl/tk and IDLE'."))
    return False


def check_gnupg():
    path = shutil.which("gpg") or shutil.which("gpg2")
    if path:
        ok(f"GnuPG found ({path}) - AmpExpress will use it for PGP signing")
        return path
    info("GnuPG (gpg) not found on PATH. PGP signing will use the pgpy package if it "
         "installs; GnuPG is the more reliable choice "
         + ("(install Gpg4win from gpg4win.org)." if IS_WINDOWS else "(sudo apt install gnupg)."))
    return None


def externally_managed():
    if sys.prefix != sys.base_prefix:      # already inside a virtual environment
        return False
    try:
        return (Path(sysconfig.get_path("stdlib")) / "EXTERNALLY-MANAGED").exists()
    except Exception:  # noqa: BLE001
        return False


def venv_python():
    sub = ("Scripts", "python.exe") if IS_WINDOWS else ("bin", "python")
    return VENV_DIR.joinpath(*sub)


def choose_python(allow_venv):
    """The interpreter pip should install into. Normally the one running this
    script; a private .venv when the system Python is externally managed."""
    if not allow_venv or not externally_managed():
        return Path(sys.executable), False
    py = venv_python()
    if not py.exists():
        info(f"This Python is managed by your operating system; creating a private "
             f"environment in {VENV_DIR} ...")
        r = run([sys.executable, "-m", "venv", VENV_DIR])
        if r.returncode != 0 or not py.exists():
            fail("Could not create the private environment:\n" + (r.stderr or r.stdout).strip()
                 + "\n       On Debian/Ubuntu/Raspberry Pi OS try:  sudo apt install python3-venv")
            return None, True
    ok(f"Installing into private environment {VENV_DIR}")
    return py, True


def ensure_pip(py):
    if run([py, "-m", "pip", "--version"]).returncode == 0:
        return True
    info("pip not found; trying to set it up ...")
    run([py, "-m", "ensurepip", "--upgrade"])
    if run([py, "-m", "pip", "--version"]).returncode == 0:
        return True
    fail("pip is not available for this Python. "
         + ("Try:  sudo apt install python3-pip" if sys.platform.startswith("linux")
            else "Re-run the Python installer and make sure 'pip' is ticked."))
    return False


# ---------------------------------------------------------------------------
# installing requirements
# ---------------------------------------------------------------------------

def install_requirements(py, reqs_path, label):
    """pip-install every applicable line individually (so one failure does not
    stop the others), then confirm each really imports. Returns the set of
    distribution names that are ready to use."""
    ready = set()
    if not reqs_path.is_file():
        fail(f"{reqs_path.name} not found next to install.py")
        return ready
    reqs = parse_requirements(reqs_path)
    heading(f"{label}  ({reqs_path.name})")
    for req in reqs:
        what = PACKAGE_INFO.get(req.name, (None, ""))[1]
        shown = f"{req.name}" + (f" - {what}" if what else "")
        if not req.applies():
            info(f"skipping {shown}: not applicable on this Python ({req.marker})")
            continue
        info(f"installing {shown} ...")
        r = run([py, "-m", "pip", "install", "--disable-pip-version-check", req.spec])
        if r.returncode != 0:
            tail = "\n".join((r.stderr or r.stdout).strip().splitlines()[-6:])
            warn(f"could not install {req.name}" + (f" ({what} will not be available)" if what else "")
                 + f":\n{tail}")
            continue
        import_name = PACKAGE_INFO.get(req.name, (req.name,))[0]
        good, err = can_import(py, import_name)
        if good:
            ok(f"{req.name} installed and imports correctly")
            ready.add(req.name)
        else:
            warn(f"{req.name} installed but does not import: {err[0]}")
    return ready


# ---------------------------------------------------------------------------
# building the standalone program
# ---------------------------------------------------------------------------

def exe_name():
    return APP_NAME + (".exe" if IS_WINDOWS else "")


def build_program(py, onedir):
    """Run PyInstaller. Returns the path of the built program, or None."""
    heading("Building the standalone program (this takes a minute or two)")
    dist, work = BUILD_DIR / "dist", BUILD_DIR / "work"
    for d in (dist, work):
        shutil.rmtree(d, ignore_errors=True)
    BUILD_DIR.mkdir(exist_ok=True)

    cmd = [py, "-m", "PyInstaller", "--noconfirm", "--clean",
           "--name", APP_NAME,
           "--distpath", dist, "--workpath", work, "--specpath", BUILD_DIR,
           "--onedir" if onedir else "--onefile"]
    if IS_WINDOWS or sys.platform == "darwin":
        cmd.append("--windowed")          # no black console window behind the GUI
    if can_import(py, "tkinterdnd2")[0]:
        cmd += ["--collect-all", "tkinterdnd2"]   # bundles its native drag-drop library
    if can_import(py, "pgpy")[0]:
        cmd += ["--hidden-import", "pgpy"]
    assets = HERE / "assets"
    if (assets / "AmpExpress.ico").is_file():
        if IS_WINDOWS:
            cmd += ["--icon", str(assets / "AmpExpress.ico")]     # icon of the .exe / shortcut
        # ship the icon files too, so the running window can use them
        cmd += ["--add-data", f"{assets / 'AmpExpress.ico'}{os.pathsep}assets",
                "--add-data", f"{assets / 'AmpExpress.png'}{os.pathsep}assets"]
    cmd.append(APP_SCRIPT)

    log = BUILD_DIR / "pyinstaller.log"
    r = run(cmd)
    log.write_text((r.stdout or "") + "\n" + (r.stderr or ""), encoding="utf-8")
    built = (dist / APP_NAME / exe_name()) if onedir else (dist / exe_name())
    if r.returncode != 0 or not built.exists():
        tail = "\n".join((r.stderr or r.stdout or "").strip().splitlines()[-12:])
        fail(f"PyInstaller failed. Full log: {log}\n{tail}")
        return None
    ok(f"built {built}")
    return built


def default_install_dir():
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / APP_NAME
    return None


def install_program(built, install_dir, onedir):
    """Copy the built program somewhere permanent so deleting this folder
    afterwards does not break the shortcut. Returns the final exe path."""
    if install_dir is None:
        return built
    install_dir = Path(install_dir)
    try:
        install_dir.mkdir(parents=True, exist_ok=True)
        if onedir:
            shutil.copytree(built.parent, install_dir, dirs_exist_ok=True)
        else:
            shutil.copy2(built, install_dir / built.name)
    except OSError as e:
        fail(f"Could not copy the program to {install_dir}: {e}\n"
             f"       If AmpExpress is open, close it and run the installer again.")
        return None
    final = install_dir / built.name
    ok(f"installed to {final}")
    return final


def ps_quote(text):
    """Quote a string as a PowerShell single-quoted literal."""
    return "'" + str(text).replace("'", "''") + "'"


def shortcut_script(target, version):
    """PowerShell that creates AmpExpress.lnk on the user's REAL desktop
    (GetFolderPath follows OneDrive-redirected desktops) and, as a backup, in
    the Start Menu. Prints one line per shortcut: KIND|full path."""
    target = Path(target)
    return (
        "$ErrorActionPreference = 'Stop'; "
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "try { "
        "$sh = New-Object -ComObject WScript.Shell; "
        f"$name = {ps_quote(APP_NAME + '.lnk')}; "
        "$places = @(@('DESKTOP', [Environment]::GetFolderPath('Desktop')), "
        "@('STARTMENU', [Environment]::GetFolderPath('Programs'))); "
        "foreach ($p in $places) { "
        "try { "
        "$lnk = Join-Path $p[1] $name; "
        "$s = $sh.CreateShortcut($lnk); "
        f"$s.TargetPath = {ps_quote(target)}; "
        f"$s.WorkingDirectory = {ps_quote(target.parent)}; "
        f"$s.IconLocation = {ps_quote(str(target) + ',0')}; "
        f"$s.Description = {ps_quote(f'{APP_NAME} {version} - AMP relay builder')}; "
        "$s.Save(); "
        "Write-Output ($p[0] + '|' + $lnk) "
        "} catch { if ($p[0] -eq 'DESKTOP') { throw } else { Write-Output ($p[0] + '|FAILED: ' + $_) } } "
        "} "
        "} catch { Write-Error $_; exit 1 }"
    )


def create_desktop_shortcut(target, version):
    heading("Desktop shortcut")
    if not IS_WINDOWS:
        warn("Desktop shortcuts are only created on Windows. "
             f"Start the program with:  {target}")
        return False
    if not Path(target).is_file():
        fail(f"The program is not at {target} (antivirus may have removed it), "
             "so there is nothing to point a shortcut at.")
        return False
    shell = shutil.which("powershell") or shutil.which("pwsh")
    if not shell:
        fail("PowerShell was not found, so the desktop shortcut could not be created. "
             f"You can start the program directly from {target}")
        return False
    r = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-Command", shortcut_script(target, version)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    found = {}
    for line in (r.stdout or "").splitlines():
        if "|" in line:
            kind, _, path = line.strip().partition("|")
            found[kind] = path
    desktop = found.get("DESKTOP", "")
    if r.returncode != 0 or not desktop or not os.path.exists(desktop):
        fail("Could not create the desktop shortcut:\n" + ((r.stderr or "") + (r.stdout or "")).strip()
             + f"\n       You can start the program directly from {target}")
        return False
    ok(f"desktop shortcut: {desktop}")
    start = found.get("STARTMENU", "")
    if start and os.path.exists(start):
        ok(f"Start Menu shortcut (backup): {start}")
    elif start:
        warn(f"Start Menu shortcut was not created: {start}")
    return True


def write_linux_launcher(py):
    """run_ampexpress.sh, so the venv is used without activating it."""
    path = HERE / "run_ampexpress.sh"
    path.write_text(f'#!/bin/sh\nexec "{py}" "{APP_SCRIPT}" "$@"\n', encoding="utf-8")
    path.chmod(0o755)
    return path


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

class _Tee:
    """Copy everything printed into install_log.txt, so a problem can be sent for diagnosis."""
    def __init__(self, stream, logfile):
        self.stream, self.logfile = stream, logfile

    def write(self, text):
        self.stream.write(text)
        try:
            self.logfile.write(text)
            self.logfile.flush()
        except Exception:  # noqa: BLE001
            pass

    def flush(self):
        self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


def _start_log():
    try:
        logfile = open(HERE / "install_log.txt", "w", encoding="utf-8")
        sys.stdout = _Tee(sys.stdout, logfile)
        sys.stderr = _Tee(sys.stderr, logfile)
    except OSError:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description=f"Install everything {APP_NAME} can use.")
    ap.add_argument("--check", action="store_true",
                    help="only report what is installed; change nothing")
    ap.add_argument("--build-exe", action="store_true",
                    help="build a standalone program with PyInstaller")
    ap.add_argument("--shortcut", action="store_true",
                    help="put a desktop shortcut to the built program (Windows)")
    ap.add_argument("--onedir", action="store_true",
                    help="build a folder instead of one single file (starts faster)")
    ap.add_argument("--install-dir", metavar="DIR",
                    help="copy the built program here "
                         "(default on Windows: %%LOCALAPPDATA%%\\AmpExpress)")
    ap.add_argument("--no-venv", action="store_true",
                    help="never create a .venv, even if the system Python is externally managed")
    args = ap.parse_args(argv)

    _start_log()
    version = read_app_version()
    print(f"{APP_NAME} {version} installer")

    heading("Checking this computer")
    if not APP_SCRIPT.is_file():
        fail(f"{APP_SCRIPT.name} not found next to install.py. If you opened a ZIP file, "
             "extract all of it first.")
        return 1
    if not check_python():
        return 1
    tk_ok = check_tkinter()
    check_gnupg()

    if args.check:
        heading("Optional packages")
        for req in parse_requirements(RUNTIME_REQS):
            imp, what = PACKAGE_INFO.get(req.name, (req.name, ""))
            if not req.applies():
                info(f"{req.name}: not applicable on this Python")
            elif can_import(sys.executable, imp)[0]:
                ok(f"{req.name} is installed" + (f" ({what})" if what else ""))
            else:
                info(f"{req.name} is NOT installed" + (f" ({what})" if what else ""))
        return 1 if FAILURES else 0

    py, used_venv = choose_python(not args.no_venv)
    if py is None or not ensure_pip(py):
        return 1

    install_requirements(py, RUNTIME_REQS, "Installing AmpExpress extras")

    final_exe = None
    if args.build_exe:
        if not install_requirements(py, BUILD_REQS, "Installing build tools") >= {"pyinstaller"}:
            fail("PyInstaller could not be installed, so the program cannot be built.")
        else:
            built = build_program(py, args.onedir)
            if built:
                target = Path(args.install_dir) if args.install_dir else default_install_dir()
                final_exe = install_program(built, target, args.onedir)
        if args.shortcut and final_exe:
            create_desktop_shortcut(final_exe, version)
    elif args.shortcut:
        fail("--shortcut needs --build-exe (there is no program to point the shortcut at).")

    launcher = write_linux_launcher(py) if (used_venv and not IS_WINDOWS) else None

    heading("Summary")
    if final_exe:
        ok(f"Program: {final_exe}")
    if launcher:
        ok(f"Or run from source with:  {launcher}" if final_exe else f"Start AmpExpress with:  {launcher}")
    elif not final_exe:
        ok(f"Start AmpExpress with:  {py} {APP_SCRIPT.name}")
    if not tk_ok:
        fail("The window cannot open until tkinter is installed (see above).")
    for w in WARNINGS:
        print(f"  note: {w.splitlines()[0]}")
    if FAILURES:
        print(f"\n{len(FAILURES)} problem(s) need attention - see the [FAIL] lines above.")
        return 1
    print("\nAll done." + (" (Some optional items were skipped - see the notes above.)" if WARNINGS else ""))
    print(f"(A copy of this report is saved in {HERE / 'install_log.txt'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

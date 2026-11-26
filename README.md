# AMP-Express

AMP-Express prepares files for FLAMP without transmitting. It turns a file into the compressed, checksummed AMP-2 blocks that FLAMP sends over the air, and wraps the result as an FLMSG relay file (`.b2s`). It can also clear-sign the original with the operator's own PGP key.

It is a MagNet utility, maintained in the [Magnet-HF](https://github.com/Magnet-HF) GitHub organization.

- **Download:** [Releases](https://github.com/Magnet-HF/AMP-Express/releases) — get `AmpExpress-vX.Y.Z.zip` under **Assets**
- **Operator guide:** `AmpExpress_Guide.pdf` (included in the zip and in this repository)
- **Problems or questions:** [Issues](https://github.com/Magnet-HF/AMP-Express/issues)
- **Changes by version:** [CHANGELOG.md](CHANGELOG.md)

## What it does

1. **Compresses** the file with LZMA, the same method FLAMP uses.
2. **Encodes** it as base64, base128 or base256 and splits it into numbered blocks, each with a CRC16 checksum, in the AMP-2 v3.0 format FLAMP reads.
3. **Wraps** the result as a relay file named with a 4-character hash, for example `7A2F_REPORT.b2s`.
4. **Signs** the original with your own PGP key, if you choose. Optional.

## Platform support

| Platform | Status |
| --- | --- |
| Windows 10 / 11 | Supported. Installed and run by the maintainer with `install_windows.bat`. |
| Linux | `install.py` supports it and the self-tests pass on Linux. Not yet confirmed on an operator's Linux station. |
| macOS | Not tested. |

## Requirements

| Item | Needed? | Notes |
| --- | --- | --- |
| Python 3.9 or newer, 64-bit, with tkinter | Yes | On Windows the installer offers to download and install Python 3.12 from python.org if none is found. |
| tkinterdnd2 | Optional | Drag-and-drop onto the window. **Browse...** works without it. Installed by the installer. |
| pgpy | Optional | Built-in PGP signing on Python below 3.13. Installed by the installer. |
| GnuPG (Gpg4win on Windows) | Only for signing on Python 3.13+ | If GnuPG is installed, AMP-Express uses it in preference to pgpy. |
| Your PGP private key file | Only for signing | Exported as a file such as `.asc`. **No key is included with AMP-Express.** Each operator uses their own. |
| A callsign | Yes | Written into the encoded file's header and the relay text. |

Exact package versions are in `requirements.txt` (runtime extras) and `requirements-build.txt` (building the `.exe`).

## Install on Windows

1. Download `AmpExpress-vX.Y.Z.zip` from [Releases](https://github.com/Magnet-HF/AMP-Express/releases).
2. Right-click the zip and choose **Extract All**. Do not run the installer from inside the zip.
3. Double-click **`install_windows.bat`**. Run it as a normal user, not as Administrator.
4. If Python is not found, answer **Y**, then click **Yes** on the Windows Administrator prompt. Only the Python installer asks for this.
5. Wait while it installs the extras and builds `AmpExpress.exe` (a minute or two the first time).
6. When it says **Finished**, start **AmpExpress** from the desktop icon or the Start Menu.

The program is installed to `%LOCALAPPDATA%\AmpExpress`. Keep the zip in case you need to reinstall.

**SmartScreen warning.** AMP-Express is not code-signed, so Windows may say it "prevented an unrecognized app from starting". Click **More info**, then **Run anyway**.

**Updating.** Close AMP-Express first, extract the newer zip and run `install_windows.bat` again. It replaces the old program and shortcut.

## Install on Linux

```sh
sudo apt install python3-tk     # tkinter, needed for the window
python3 install.py              # installs extras (creates .venv if the system Python is locked)
./run_ampexpress.sh             # start the program
```

Other `install.py` options: `--check` (report only), `--build-exe` (standalone program), `--onedir`, `--install-dir DIR`, `--no-venv`, `--shortcut` (Windows, with `--build-exe`).

## Quick start

1. Open **AmpExpress**.
2. Drag your file onto the gray drop area, or click **Browse...**.
3. Type your **Callsign**.
4. Leave **Block size** at 64, **Encoding** at base64 and **Compress with LZMA** ticked unless your net specifies otherwise.
5. Click **Choose...** and pick an **Output folder**.
6. Click **Encode**.
7. Click **Validate relay output**. It decodes the relay file, checks every block's checksum and confirms it matches exactly.

The **Log** panel at the bottom records each step and any errors.

## Settings

| Setting | Default | What it does |
| --- | --- | --- |
| Callsign | none (required) | Written into the file header and the relay text. |
| Block size | 64 bytes | Data per block, 16 to 2048 in steps of 16. Smaller blocks cost less to repeat after a bad stretch of signal. FLAMP does not set this by mode; use what your net agrees on. |
| Encoding | base64 | base64 is safest. base128 and base256 are denser. The receiving FLAMP detects which was used. |
| Compress with LZMA | on | Usually shortens the transmission. |
| Output folder | none (required) | Where the finished files are saved. |

Settings are remembered per user in `~/.ampexpress/settings.json` (on Windows, `.ampexpress\settings.json` in your home folder). The passphrase is never stored.

## PGP signing (optional)

1. Check the line under the signing checkbox reads `backend: gpg` or `backend: pgpy`. Either means signing is ready.
2. Export your **private** key to a file (for example `mykey.asc`).
3. Tick **Sign the loaded file directly with a PGP key**, click **Load key...** and pick the file.
4. Leave **Hash algorithm** at SHA512 unless your net specifies another.
5. **Insert ".sig" before extension** on gives `REPORT.sig.b2s`; off gives `REPORT_sig.b2s`.
6. Click **Encode**.

Signing writes two files: the clear-signed copy of your original, and the relay file built from that signed copy. The original is not changed.

The **Passphrase** box is not used at this time. Leave it empty unless Magnet S2 or your regional hub directs you to use it.

## Output files

| File | When | What it is |
| --- | --- | --- |
| `4HEX_originalname.ext` (e.g. `7A2F_REPORT.b2s`) | Always | The relay file. The prefix is the file's hash, the same ID in every block. |
| `originalname.sig.ext` | Signing on | Your original, clear-signed with your PGP key. |

The relay file starts with `DE <callsign>`, then `FLAMP Relay`, then the encoded blocks, and ends with `DE <callsign>`.

## Command line

The window is all most operators need. The Python script also encodes from a command prompt (plain AMP output, no FLMSG wrapper):

```sh
python AmpExpress.py REPORT.b2s --call K7RIE --base 64 --blocksize 64 -o REPORT.amp
python AmpExpress.py --help
python AmpExpress.py --version
```

Options: `--callto` (default QST), `--info`, `--desc`, `--blocksize`, `--base {64,128,256}`, `--no-compress`, `--repeat`, `--header-repeat`, `-o`. The installed `AmpExpress.exe` is window-only and prints nothing in a command prompt.

## Troubleshooting

| Problem | Likely cause | Fix |
| --- | --- | --- |
| Windows blocked an unrecognized app | Not code-signed | **More info**, then **Run anyway**. |
| Installer: "Could not copy the program ... Permission denied" | AMP-Express is open | Close it and run `install_windows.bat` again. |
| Dragging a file shows a no-entry sign | Started as Administrator | Start it normally, or use **Browse...**. |
| PGP signing area grayed out | No gpg and no working pgpy (Python 3.13+) | Install Gpg4win and restart, or reinstall with Python 3.12. |
| Signing fails with a key error | Public key loaded | Export and load the private (secret) key. |
| No desktop icon | Shortcut step did not finish, or Desktop is in OneDrive | Check the Start Menu and `%LOCALAPPDATA%\AmpExpress`, then run the installer again. |
| Installer says Python not found right after installing it | Open window can't see the new Python | Close it and run `install_windows.bat` again; restart Windows if needed. |

Logs: `install_log.txt` (next to `install.py`, written every install) and `build/pyinstaller.log`.

## Reporting a problem

Open an [issue](https://github.com/Magnet-HF/AMP-Express/issues/new/choose) and include the AMP-Express version (window title or `--version`), Windows or Linux version, Python version, what you clicked, and the text of the **Log** panel or `install_log.txt`. Do not attach private keys, passphrases or real operational traffic.

## Development

```sh
python test_ampexpress.py      # self-tests (one test skips if gpg is not installed)
python install.py --build-exe  # build the standalone program
```

`AmpExpress.py` is a single-file build kept that way on purpose, so operators can run one script. Build output (`build/`, `dist/`, `.venv/`), logs and settings are kept out of Git.

## Credits and license

The AMP-2 encoding, CRC16 checksum and base64/128/256 encoders are ported from **flamp** by Dave Freese, W1HKJ ([w1hkj/flamp](https://github.com/w1hkj/flamp)), and the relay wrapping from **flmsg** ([w1hkj/flmsg](https://github.com/w1hkj/flmsg)). See [NOTICE.md](NOTICE.md).

AMP-Express is free software under the [GNU GPL v3 or later](LICENSE) (GPL-3.0-or-later). You may use, copy, change and share it; versions you share must stay under the same license and keep these credits. It comes with no warranty.

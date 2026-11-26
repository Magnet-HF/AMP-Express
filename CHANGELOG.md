# Changelog

All published versions of AMP-Express. Versions are never re-published; every change gets a new version number.

## v2.0.1 — 2026-11 (first release in Magnet-HF/AMP-Express)

### Fixed
- **Validate after signing.** With PGP signing on, **Validate relay output** checked the signed `.sig` file instead of the relay file and reported "no SIZE line found". It now checks the relay file against the signed file it was built from. Unsigned encodes behave as before.
- **pgpy signatures with trailing spaces.** Lines ending in spaces or tabs produced signatures that GnuPG reported as BAD. Trailing whitespace is now stripped before signing, as RFC 4880 §7.1 specifies.
- **Console flashes on Windows.** Calls to `gpg.exe` no longer pop up a black console window from the packaged program.

### Added
- Windows installer (`install_windows.bat` + `install.py`): finds or offers to install Python 3.12, installs the optional extras, builds `AmpExpress.exe`, installs it to `%LOCALAPPDATA%\AmpExpress`, and creates Desktop and Start Menu shortcuts. Writes `install_log.txt`.
- Linux install path (`python3 install.py`, `run_ampexpress.sh`).
- Application icon (`assets/`), shown on the window, taskbar and `.exe`.
- Version shown in the window title and header; `--version` on the command line.
- `requirements.txt`, `requirements-build.txt`, self-tests (`test_ampexpress.py`) and the operator guide (`AmpExpress_Guide.pdf`).

### Changed
- Licensed under GPL-3.0-or-later, matching the flamp and flmsg code it is ported from. Added `LICENSE` and a license header in `AmpExpress.py`.
- Script renamed from `AMPEXPRESS_all_in_oneV1.py` to `AmpExpress.py`.

### Compatibility
- Output format (AMP-2 blocks, relay file layout, `.b2s` naming) is unchanged from v1.0.
- Settings file location is unchanged (`~/.ampexpress/settings.json`).
- To upgrade from v1.0 on Windows: extract the v2.0.1 zip and run `install_windows.bat`. To keep running the script directly, use `python AmpExpress.py` in place of the old file name.

## v1.0 — original release

Published as [Amp-Express-v1.0](https://github.com/Magnet-HF/Mag-Windows/releases/tag/Amp-Express-v1.0) in Magnet-HF/Mag-Windows as the single script `AMPEXPRESS_all_in_oneV1.py`. That release remains available.

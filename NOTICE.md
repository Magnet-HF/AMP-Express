# Notice and attribution

## AMP-Express

Author and maintainer: K7RIE, for MagNet (Magnet-HF).

## Third-party work

AMP-Express contains Python ports of code from the W1HKJ (Dave Freese) NBEMS programs:

| Part of AmpExpress.py | Ported from |
| --- | --- |
| CRC16 checksum | flamp `src/include/crc16.h` |
| base64 / base128 / base256 encoders | flamp `src/utils/base64.cxx`, `base128.cxx`, `base256.cxx` |
| AMP-2 v3.0 block format | flamp v2.2.14, [github.com/w1hkj/flamp](https://github.com/w1hkj/flamp) |
| FLMSG relay (`.b2s`) wrapping | flmsg, [github.com/w1hkj/flmsg](https://github.com/w1hkj/flmsg) |

Optional runtime packages (installed separately, not bundled in the source): tkinterdnd2, pgpy, PyInstaller (build only), GnuPG / Gpg4win.

## License

AMP-Express is free software, licensed under the **GNU General Public License, version 3 or (at your option) any later version** (GPL-3.0-or-later). The full text is in [LICENSE](LICENSE).

The flamp and flmsg source files it is ported from carry the same notice ("version 3 of the License, or (at your option) any later version"), so AMP-Express is distributed under the same terms.

AMP-Express is provided without any warranty. See the LICENSE file for details.

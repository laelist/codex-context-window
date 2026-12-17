# Third-party notices

The [MIT license](LICENSE) covers the original Codex Context Window code and assets.
The Windows release also contains software distributed under the terms below.
Keep this file and the accompanying `licenses` directory with the executable.

## Qt, PySide6 and Shiboken

The Windows build uses unmodified shared libraries from the Qt project,
copyright The Qt Company Ltd. and other contributors. We distribute these
libraries under the GNU Lesser General Public License, version 3 only.
See [LGPL v3](licenses/LGPL-3.0-only.txt), the incorporated
[GPL v3](licenses/GPL-3.0-only.txt) and
[third-party notices for Qt and Shiboken](licenses/Qt-third-party.txt).

| Component | Version | Distribution |
| --- | --- | --- |
| Qt Core, GUI and Widgets, Windows platform and ICO plugins | 6.8.3 | [PySide6 Essentials](https://pypi.org/project/PySide6-Essentials/6.8.3/#files) |
| PySide6 bindings for Core, GUI and Widgets | 6.8.3 | [PySide6 Essentials](https://pypi.org/project/PySide6-Essentials/6.8.3/#files) |
| Shiboken support library | 6.8.3 | [shiboken6](https://pypi.org/project/shiboken6/6.8.3/#files) |

Portions of this software are copyright © 2024 The FreeType Project
(www.freetype.org). All rights reserved. We use FreeType under the FreeType
Project License. The Qt notices include optional components whose presence
depends on upstream build options.

### Corresponding source code

Download the application source and packaging scripts from the same tag as
your executable on the [releases page](https://github.com/laelist/codex-context-window/releases).
The corresponding library sources, including their build files, are available
from Qt at the links below.

| Library | Source archive | SHA-256 |
| --- | --- | --- |
| Qt Base | [qtbase-everywhere-src-6.8.3.tar.xz](https://download.qt.io/archive/qt/6.8/6.8.3/submodules/qtbase-everywhere-src-6.8.3.tar.xz) | `56001b905601bb9023d399f3ba780d7fa940f3e4861e496a7c490331f49e0b80` |
| PySide6 and Shiboken | [pyside-setup-everywhere-src-6.8.3.tar.xz](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.8.3-src/pyside-setup-everywhere-src-6.8.3.tar.xz) | `d2c896f7f1a6a7ea4c9f98cfe317272fd139703ddf612b86999f09e48aeef0e6` |

### Rebuilding with modified libraries

You may modify or replace the LGPL libraries, relink the application and
reverse engineer the combined work to debug those modifications. The Windows
executable unpacks its shared libraries at launch. To keep a replacement
across launches, rebuild the executable with your libraries.

1. Extract the matching application source. In its root directory, prepare a
   clean 64-bit Windows environment with CPython 3.12.

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
   ```

2. Build your modified shared libraries using the
   [Qt for Windows](https://doc.qt.io/qt-6.8/windows-building.html) and
   [Qt for Python](https://doc.qt.io/qtforpython-6.8/building_from_source/windows.html)
   instructions. Keep the architecture, ABI and plugin paths compatible.
   In `.venv\Lib\site-packages`, replace the relevant DLLs, plugins or
   extension modules under `PySide6` and `shiboken6`. Alternatively, install your
   replacement wheels into this environment with
   `pip install --force-reinstall --no-deps` followed by their local paths.
3. Launch the source version for testing, then package the same environment.

   ```powershell
   .\.venv\Scripts\python.exe scripts\window_tool.pyw
   .\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm tools/windows.spec
   ```

4. Use the rebuilt executable from `dist`. A later update to an official
   release will restore that release's bundled libraries.

## Python and supporting libraries

| Component | Terms and source |
| --- | --- |
| CPython 3.12.16 | [Python license and copyright notices](licenses/Python.txt), [incorporated software notices](licenses/Python-third-party.txt), [source](https://github.com/python/cpython/tree/v3.12.16) |
| OpenSSL 3.5.10 | Copyright The OpenSSL Project Authors. [Apache License 2.0](licenses/OpenSSL.txt), [source](https://github.com/openssl/openssl/tree/openssl-3.5.10) |
| bzip2, liblzma, libffi, zlib, Expat and SQLite | [Additional runtime library notices](licenses/Python-libraries.txt). SQLite is in the [public domain](https://sqlite.org/copyright.html). |
| PyInstaller 6.16.0 | [GPL v2 or later with the bootloader exception, Apache 2.0 for runtime hooks](licenses/PyInstaller.txt), [source](https://github.com/pyinstaller/pyinstaller/tree/v6.16.0) |

Additional upstream sources include [bzip2](https://sourceware.org/bzip2/),
[liblzma](https://tukaani.org/xz/), [libffi](https://github.com/libffi/libffi),
[zlib](https://zlib.net/), [Expat](https://github.com/python/cpython/tree/v3.12.16/Modules/expat)
and [SQLite](https://sqlite.org/src/).
The Python notices retain upstream acknowledgements for optional modules.
Their inclusion does not imply every module ships in this build.

## Windows prerequisite

The Microsoft Visual C++ x64 runtime is installed separately under Microsoft's
terms. If needed, use [Microsoft's supported redistributable downloads](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist).

# SPDX-License-Identifier: GPL-3.0-or-later
"""Pack the plugin into a zip suitable for Krita's
"Tools -> Scripts -> Import Python Plugin from File..." action.

Usage:  python build_zip.py [output.zip]
"""
from __future__ import annotations

import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
PKG = "krita_printer_plugin"
ZIP_NAME = "krita_printer_plugin-1.2.zip"
EXTRA_FILES = ("README.md", "CHANGELOG.md", "LICENSE")


def build(output: str | None = None) -> str:
    if not output:
        out_dir = os.path.join(ROOT, "dist")
        os.makedirs(out_dir, exist_ok=True)
        output = os.path.join(out_dir, ZIP_NAME)
    pkg_dir = os.path.join(ROOT, PKG)
    desktop = os.path.join(ROOT, PKG + ".desktop")
    if not os.path.isfile(os.path.join(pkg_dir, "__init__.py")):
        raise SystemExit("Package directory is incomplete: %s" % pkg_dir)
    if not os.path.isfile(desktop):
        raise SystemExit("Desktop file is missing: %s" % desktop)

    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        # The desktop file must be at the archive root.
        archive.write(desktop, PKG + ".desktop")
        # Krita's importer looks for an explicit directory entry "<name>/"
        # and for "<name>/__init__.py" inside the archive.
        archive.writestr(zipfile.ZipInfo(PKG + "/"), b"")
        for dirpath, dirnames, filenames in os.walk(pkg_dir):
            dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
            for filename in sorted(filenames):
                if filename.endswith((".pyc", ".pyo")):
                    continue
                full = os.path.join(dirpath, filename)
                arcname = os.path.relpath(full, ROOT).replace(os.sep, "/")
                archive.write(full, arcname)
        for name in EXTRA_FILES:
            extra = os.path.join(ROOT, name)
            if os.path.isfile(extra):
                archive.write(extra, name)
    return output


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else None
    path = build(target)
    print("Built:", path, "(%d bytes)" % os.path.getsize(path))
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            print("  ", name)

"""Build a single-file Python archive (.pyz) of the package.

A zipapp is not an .exe, but it is one file, needs only an installed Python
3.9+ with PySide6/Pillow/OpenCV, and is handy for portable testing.

Usage:
    py tools/build_zipapp.py            # -> dist/MemoryCalendar.pyz
    py -m pip install PySide6... ; py dist/MemoryCalendar.pyz
"""
import os
import shutil
import tempfile
import zipapp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")
TARGET = os.path.join(DIST, "MemoryCalendar.pyz")


def main():
    os.makedirs(DIST, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        pkg = os.path.join(tmp, "memory_calendar")
        shutil.copytree(os.path.join(ROOT, "memory_calendar"), pkg,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for name in ("__main__.py", "app.py", "bridge.py"):
            if not os.path.exists(os.path.join(pkg, name)):
                raise SystemExit("package is incomplete: " + name)
        zipapp.create_archive(tmp, TARGET, interpreter="/usr/bin/env python3",
                              main="memory_calendar.app:main",
                              compressed=True)
    print("built", TARGET, "%.1f KB" % (os.path.getsize(TARGET) / 1024))


if __name__ == "__main__":
    main()

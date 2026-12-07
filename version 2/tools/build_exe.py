"""Build a standalone Memory Calendar executable with PyInstaller.

Usage:
    py tools/build_exe.py                # one folder (starts faster)
    py tools/build_exe.py --onefile      # single executable
    py tools/build_exe.py --clean        # remove build/ and dist/ first

Run it from the repository root. The package is imported by the launcher
(Memory_Calendar.py), so PyInstaller follows the imports automatically; only
the icon files have to be added as data.
"""
import argparse
import os
import platform
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def icon_args():
    system = platform.system()
    if system == "Windows":
        names = ["iconDone.ico", "iconDone_512.png"]
    elif system == "Darwin":
        names = ["iconDone.icns", "iconDone_512.png"]
    else:
        names = ["iconDone_512.png"]
    args = []
    for name in names:
        path = os.path.join(ROOT, name)
        if os.path.exists(path):
            args += ["--add-data", "%s%s." % (path, os.pathsep)]
    ico = ""
    if system == "Windows":
        ico = os.path.join(ROOT, "iconDone.ico")
    elif system == "Darwin":
        ico = os.path.join(ROOT, "iconDone.icns")
    if ico and os.path.isfile(ico):
        args += ["--icon", ico]
    return args


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--onefile", action="store_true",
                        help="produce one executable instead of a folder")
    parser.add_argument("--clean", action="store_true")
    parser.add_argument("--name", default="MemoryCalendar")
    args = parser.parse_args()

    entry = os.path.join(ROOT, "Memory_Calendar.py")
    if not os.path.exists(entry):
        raise SystemExit("run from the repository root")
    if args.clean:
        for folder in ("build", "dist"):
            shutil.rmtree(os.path.join(ROOT, folder), ignore_errors=True)

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm",
           "--windowed", "--name", args.name]
    cmd += ["--onefile"] if args.onefile else []
    cmd += icon_args()
    cmd += ["--paths", ROOT, entry]

    print(" ".join(cmd))
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        raise SystemExit(result.returncode)
    print("\nBuilt. Look in dist/")
    if platform.system() == "Darwin":
        print("Tip: `open dist/%s.app`" % args.name)
    elif platform.system() == "Windows":
        print("Tip: run dist\\%s\\%s.exe" % (args.name, args.name)
              if not args.onefile else
              "Tip: run dist\\%s.exe" % args.name)


if __name__ == "__main__":
    main()

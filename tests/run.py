"""Run the add-on's tests in real Blender builds: python tests/run.py [test_name ...]

With --gui it instead runs tests/gui_compat.py in a real window per build (clicks are simulated with
--enable-event-simulate, laid out for a 1500x900 window; do not touch the mouse meanwhile).

Each tests/test_*.py runs in its own `blender -b --factory-startup --python <test>` per Blender build.
Builds come from env BLENDER_EXE (paths separated by os.pathsep); by default the oldest build the add-on
supports (bl_info "blender") plus the newest installed, found under C:\Programs\BlenderVersions.
Fixture assets are copied from PHA_TEST_LIBRARY to PHA_TEST_WORK (see tests/fixtures.py); the real library is
never touched. Exit code is non-zero if any test failed.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
VERSIONS = Path(r"C:\Programs\BlenderVersions")
DEFAULT_BUILDS = [
    VERSIONS / "blender-4.5.8-LTS" / "blender.exe",
    VERSIONS / "blender-5.3.0-alpha" / "blender.exe",
]


def builds():
    env = os.environ.get("BLENDER_EXE")
    return [Path(p) for p in env.split(os.pathsep) if p] if env else DEFAULT_BUILDS


def main(names):
    gui = "--gui" in names
    names = [n for n in names if n != "--gui"]
    tests = [TESTS / "gui_compat.py"] if gui else sorted(TESTS.glob("test_*.py"))
    if names:
        tests = [t for t in tests if t.stem in names or t.name in names]
    failed = 0
    for exe in builds():
        for test in tests:
            if gui:
                args = [str(exe), "--factory-startup", "--enable-event-simulate", "--window-geometry", "100", "100", "1500", "900"]
            else:
                args = [str(exe), "-b", "--factory-startup"]
            proc = subprocess.run(
                args + ["--python", str(test)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            version = re.search(r"Blender (\d\S*)", proc.stdout)
            lines = proc.stdout.splitlines()
            summary = next((line for line in reversed(lines) if line.startswith("SUMMARY")), "SUMMARY no result")
            problems = [line for line in lines if line.startswith(("FAIL", "EXCEPTION"))]
            skipped = [line for line in lines if line.startswith("SKIP")]
            ok = proc.returncode == 0 and summary.endswith(" 0 failed")
            failed += 0 if ok else 1
            print(f"{'ok  ' if ok else 'FAIL'} {exe.parent.name} {version.group(1) if version else '?'} {test.name}: {summary}")
            for line in problems + skipped:
                print("     " + line)
            if not ok and not problems:
                print(proc.stdout[-3000:], proc.stderr[-3000:])
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main(sys.argv[1:])

"""Runs the classes of test_deskbox.py side by side, each in a process of its own. Needs Docker and the image.

    python3 -m tests.side_by_side
"""

import re
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor

MODULE = "tests.test_deskbox"


def run(name: str) -> tuple[bool, int]:
    """Whether all tests of the class passed, and how many ran."""
    tests = subprocess.Popen([sys.executable, "-m", "unittest", "-v", f"{MODULE}.{name}"],
                             stderr=subprocess.PIPE, text=True)
    ran = 0
    for line in tests.stderr:
        print(f"{name}: {line}", end="", flush=True)
        if count := re.match(r"Ran (\d+) tests? in ", line):
            ran = int(count[1])
    return tests.wait() == 0, ran


def main() -> None:
    suite = unittest.defaultTestLoader.loadTestsFromName(MODULE)
    names = [type(test).__name__ for part in suite for test in list(part)[:1]]
    with ThreadPoolExecutor(len(names)) as pool:
        results = dict(zip(names, pool.map(run, names)))
    ran, expected = sum(count for _, count in results.values()), suite.countTestCases()
    failed = [name for name, (passed, _) in results.items() if not passed]
    print(f"Ran {ran} of {expected} tests in {len(results)} classes. Failed: {', '.join(failed) or 'none'}")
    sys.exit(bool(failed) or ran != expected)


if __name__ == "__main__":
    main()

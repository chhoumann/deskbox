"""Runs the classes of test_deskbox.py side by side, one for each CPU. Needs Docker and the image.

    python3 -m tests.side_by_side
"""

import os
import re
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor

from tests import test_deskbox


def run(name: str) -> tuple[bool, int]:
    """Whether all tests of the class passed, and how many ran."""
    tests = subprocess.Popen([sys.executable, "-m", "unittest", "-v", f"{test_deskbox.__name__}.{name}"],
                             stderr=subprocess.PIPE, text=True)
    ran = 0
    for line in tests.stderr:
        print(f"{name}: {line}", end="", flush=True)
        if count := re.match(r"Ran (\d+) tests? in ", line):
            ran = int(count[1])
    return tests.wait() == 0, ran


def main() -> None:
    suite = unittest.defaultTestLoader.loadTestsFromModule(test_deskbox)
    # The largest first, because the longest class decides when the run ends.
    classes = sorted((part for part in suite if part.countTestCases()), key=lambda part: -part.countTestCases())
    names = [type(next(iter(part))).__name__ for part in classes]
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        results = dict(zip(names, pool.map(run, names)))
    ran, expected = sum(count for _, count in results.values()), suite.countTestCases()
    failed = [name for name, (passed, _) in results.items() if not passed]
    print(f"Ran {ran} of {expected} tests in {len(results)} classes. Failed: {', '.join(failed) or 'none'}")
    sys.exit(bool(failed) or ran != expected or not ran)


if __name__ == "__main__":
    main()

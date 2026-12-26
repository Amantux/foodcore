#!/usr/bin/env python3
"""Fail unless a release tag names the version the package declares.

Usage: python wheelcheck/check_tag.py <tag> <path-to-pyproject.toml>
"""
import re
import sys


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: check_tag.py <tag> <pyproject.toml>", file=sys.stderr)
        return 2
    tag, path = argv[1], argv[2]
    # A regex, not tomllib: the project's floor is 3.10, which has none.
    with open(path, encoding="utf-8") as handle:
        found = re.search(r'^version = "([^"]+)"', handle.read(), re.MULTILINE)
    declared = found.group(1) if found else None
    if declared is None or tag != f"v{declared}":
        print(f"tag {tag} does not match pyproject.toml version {declared}",
              file=sys.stderr)
        return 1
    print(f"tag {tag} matches pyproject.toml")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

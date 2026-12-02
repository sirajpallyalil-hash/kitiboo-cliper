"""Turn a Netscape cookies.txt into the COOKIES_B64 value.

Usage:
    python scripts/make_cookies_b64.py path\\to\\cookies.txt

Then paste the printed value into the COOKIES_B64 environment variable
(or upload the file itself and use COOKIES_FILE instead).
"""
from __future__ import annotations

import base64
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    path = Path(sys.argv[1])
    if not path.exists():
        print(f"File not found: {path}")
        return 1
    data = path.read_bytes()
    if b"Netscape HTTP Cookie File" not in data and b"\t" not in data:
        print("That doesn't look like a Netscape cookies.txt file.")
        return 1
    print(base64.b64encode(data).decode("ascii"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

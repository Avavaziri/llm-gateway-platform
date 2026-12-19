"""Tiny HTTP probe used by `helm test`, so the test pod needs no extra image.

python -m llm_gateway.probe http://llm-gateway/readyz
"""

from __future__ import annotations

import sys

import httpx


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -m llm_gateway.probe URL", file=sys.stderr)
        return 2
    try:
        response = httpx.get(argv[1], timeout=10)
    except httpx.HTTPError as exc:
        print(f"probe failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"{argv[1]} -> {response.status_code} {response.text[:200]}")
    return 0 if response.status_code == 200 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))

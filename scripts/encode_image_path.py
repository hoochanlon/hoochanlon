#!/usr/bin/env python3
"""Convert a repository file path to a URL-encoded relative path."""

import argparse
import unicodedata
from pathlib import Path
from urllib.parse import quote


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", help="File path relative to the repository root")
    args = parser.parse_args()

    image_path = (REPOSITORY_ROOT / args.path).resolve()
    try:
        relative_path = image_path.relative_to(REPOSITORY_ROOT)
    except ValueError:
        parser.error("path must point to a file inside the repository")
    if not image_path.is_file():
        parser.error(f"file does not exist: {args.path}")

    normalized_path = unicodedata.normalize("NFC", relative_path.as_posix())
    print(f"./{quote(normalized_path, safe='/-._~')}")


if __name__ == "__main__":
    main()

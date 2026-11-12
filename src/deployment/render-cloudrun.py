"""Render a deployment with immutable image digests; no credentials are embedded."""

import argparse
import re
from pathlib import Path


def main() -> None:
    """Validate image references and write the service manifest."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", required=True)
    parser.add_argument("--api", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    text = Path(__file__).with_name("cloudrun.app.yaml").read_text()
    for name, value in (("FRONTEND_IMAGE", args.frontend), ("API_IMAGE", args.api)):
        if not re.fullmatch(r"[a-z0-9./_-]+@sha256:[0-9a-f]{64}", value):
            parser.error(f"{name} must be an Artifact Registry image pinned by SHA-256")
        text = text.replace(name, value)
    args.output.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()

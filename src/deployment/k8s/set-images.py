"""Pin the GKE deployment to two images by digest, in kustomization.yaml next to this file."""

import argparse
import re
from pathlib import Path

REGISTRY = "us-central1-docker.pkg.dev/jovial-root-508703-n0/surveyscout"
DIGEST = re.compile(r"(?P<name>[a-z0-9./_-]+)@(?P<digest>sha256:[0-9a-f]{64})")


def pin(text: str, image: str, reference: str) -> str:
    """Replace the newName and digest of one kustomize image entry; fail if it is not there once."""
    match = DIGEST.fullmatch(reference)
    if not match or match["name"] != f"{REGISTRY}/{image.removeprefix('surveyscout-')}":
        raise ValueError(f"{image} must be {REGISTRY}/... pinned by SHA-256, not {reference!r}")
    entry = re.compile(rf"(- name: {image}\r?\n\s+newName: )\S+(\r?\n\s+digest: )\S+")
    text, count = entry.subn(rf"\g<1>{match['name']}\g<2>{match['digest']}", text)
    if count != 1:
        raise ValueError(f"kustomization.yaml has {count} entries for {image}, expected 1")
    return text


def main() -> None:
    """Validate both image references and rewrite the kustomization in place."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", required=True, help="the API image, registry/api@sha256:...")
    parser.add_argument("--frontend", required=True, help="the frontend image built for GKE")
    parser.add_argument("--file", type=Path, default=Path(__file__).with_name("kustomization.yaml"))
    args = parser.parse_args()
    text = args.file.read_bytes().decode("utf-8")  # bytes: line endings stay as they are
    text = pin(text, "surveyscout-api", args.api)
    text = pin(text, "surveyscout-frontend", args.frontend)
    args.file.write_bytes(text.encode("utf-8"))


if __name__ == "__main__":
    main()

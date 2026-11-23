"""Put the 9 Olist CSV files in a folder, for the loader. Standard library only.

    python scripts/fetch_olist.py --out dataset              # download from Kaggle (needs a token, see below)
    python scripts/fetch_olist.py --out dataset --fixture    # write the small synthetic test fixture instead

The download uses Kaggle's public API with HTTP basic auth: KAGGLE_USERNAME and KAGGLE_KEY in the environment, or the
file named by KAGGLE_CONFIG (default ~/.kaggle/kaggle.json). The token is read only here and never written anywhere.
The raw files are never committed (.gitignore) and never copied into the runtime image (see Dockerfile).
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.load_real_data import TABLES  # noqa: E402

DOWNLOAD_URL = "https://www.kaggle.com/api/v1/datasets/download/olistbr/brazilian-ecommerce"
EXPECTED_FILES = frozenset(table.file for table in TABLES)
MAX_DOWNLOAD_BYTES = 200_000_000  # the zip is about 45 MB; refuse anything far larger


def credentials() -> tuple[str, str] | None:
    username, key = os.environ.get("KAGGLE_USERNAME"), os.environ.get("KAGGLE_KEY")
    if username and key:
        return username, key
    config = Path(os.environ.get("KAGGLE_CONFIG", Path.home() / ".kaggle" / "kaggle.json"))
    if config.is_file():
        data = json.loads(config.read_text(encoding="utf-8"))
        return data["username"], data["key"]
    return None


def download(username: str, key: str) -> bytes:
    token = base64.b64encode(f"{username}:{key}".encode()).decode()
    request = urllib.request.Request(DOWNLOAD_URL, headers={"Authorization": f"Basic {token}"})
    with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310  (fixed https URL)
        body = response.read(MAX_DOWNLOAD_BYTES + 1)
    if len(body) > MAX_DOWNLOAD_BYTES:
        raise ValueError("The download is larger than expected; refusing it.")
    return body


def extract(archive: bytes, out: Path) -> list[str]:
    """Extract only the expected CSV names, flat into out. Any other member is ignored, so no path can escape."""
    out.mkdir(parents=True, exist_ok=True)
    written = []
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        for member in bundle.infolist():
            name = Path(member.filename).name
            if name in EXPECTED_FILES and not member.is_dir():
                (out / name).write_bytes(bundle.read(member))
                written.append(name)
    missing = EXPECTED_FILES - set(written)
    if missing:
        raise ValueError(f"The archive is missing {', '.join(sorted(missing))}.")
    return sorted(written)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=ROOT / "dataset")
    parser.add_argument("--fixture", action="store_true", help="write the synthetic test fixture, not the real data")
    args = parser.parse_args(argv)
    if args.fixture:
        from data.olist_fixture import write_fixture

        print(f"wrote the synthetic fixture to {write_fixture(args.out)}")
        return 0
    if EXPECTED_FILES <= {path.name for path in args.out.glob("*.csv")}:
        print(f"{args.out} already holds the 9 files; nothing to download.")
        return 0
    found = credentials()
    if found is None:
        print(
            "No Kaggle token. Set KAGGLE_USERNAME and KAGGLE_KEY, or put kaggle.json in ~/.kaggle, or download the "
            "dataset by hand from https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce into "
            f"{args.out}.",
            file=sys.stderr,
        )
        return 2
    names = extract(download(*found), args.out)
    print(f"downloaded and extracted {len(names)} files to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

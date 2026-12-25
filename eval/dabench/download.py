"""Download the InfiAgent-DABench validation data, pinned to one commit:

uv run python -m eval.dabench.download [--dir benchmarks/infiagent-dabench]

Only examples/DA-Agent/data/ of the archive is kept: the questions, the labels, and the CSV files.
Nothing in the archive is run or imported. The data is CC BY-NC 4.0, so the directory is
gitignored and never published (docs/design/2026-12-23-dabench-eval.md).
"""

import argparse
import hashlib
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parents[2]
DABENCH_DIR = REPO_ROOT / "benchmarks" / "infiagent-dabench"
SOURCE_SHA = "3d6c4a70198e0a41fadf539f5b43c88b8c1a2d9c"
SOURCE_URL = f"https://codeload.github.com/InfiAgent/InfiAgent/tar.gz/{SOURCE_SHA}"
DATA_PREFIX = "examples/DA-Agent/data/"
QUESTIONS_FILE = "da-dev-questions.jsonl"
LABELS_FILE = "da-dev-labels.jsonl"
TABLES_DIR = "da-dev-tables"
EXPECTED_SHA256 = {
    QUESTIONS_FILE: "49ae783b20ecb60449ce1443c524e89f8ca8353a04e05e4d14a055b7a6f06126",
    LABELS_FILE: "83b8fb8133c1794fcb6b42435e9cce124d22f68b71e2eedb37c973e40b5a18c2",
}


def _data_files(archive: Path) -> dict[PurePosixPath, bytes]:
    """The regular files under the data folder, by path relative to it."""
    files: dict[PurePosixPath, bytes] = {}
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar.getmembers():
            rest = "/".join(PurePosixPath(member.name).parts[1:])  # drop the archive's root
            if not rest.startswith(DATA_PREFIX):
                continue
            relative = PurePosixPath(rest[len(DATA_PREFIX) :])
            if relative.is_absolute() or ".." in relative.parts or not relative.parts:
                raise ValueError(f"archive member escapes the data folder: {member.name}")
            if not member.isfile():
                continue
            extracted = tar.extractfile(member)
            if extracted is None:
                continue
            files[relative] = extracted.read()
    return files


def extract_data(archive: Path, target: Path, expected: dict[str, str] = EXPECTED_SHA256) -> None:
    """Write the archive's data folder into target, after checking the hashes. Refuses an archive
    member outside the folder, and a target whose existing files differ."""
    files = _data_files(archive)
    for name, digest in expected.items():
        content = files.get(PurePosixPath(name))
        if content is None or hashlib.sha256(content).hexdigest() != digest:
            raise ValueError(f"{name} is missing or does not match its pinned sha256")
    for relative, content in files.items():
        path = target / relative
        if path.exists() and path.read_bytes() != content:
            raise ValueError(f"{path} exists with other contents; not overwritten")
    for relative, content in files.items():
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(content)


def download(target: Path = DABENCH_DIR) -> None:
    """Fetch the pinned archive and extract its data folder into target."""
    request = urllib.request.Request(SOURCE_URL, headers={"User-Agent": "da-agent-eval"})
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "source.tar.gz"
        # A fixed https URL, never a caller's: the scheme check S310 asks for holds by construction.
        with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310
            archive.write_bytes(response.read())
        extract_data(archive, target)


def main() -> int:
    parser = argparse.ArgumentParser(description="Download InfiAgent-DABench validation data.")
    parser.add_argument("--dir", type=Path, default=DABENCH_DIR)
    args = parser.parse_args()
    try:
        download(args.dir)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    rows = {
        name: len((args.dir / name).read_text(encoding="utf-8").splitlines())
        for name in EXPECTED_SHA256
    }
    print(f"{args.dir}: {rows}, {len(list((args.dir / TABLES_DIR).glob('*.csv')))} CSV files")
    return 0


if __name__ == "__main__":
    sys.exit(main())

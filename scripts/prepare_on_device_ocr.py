"""Provision digest-pinned PP-OCRv6 Android assets under artifacts/."""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
import shutil
import time
from urllib.request import Request, urlopen

import yaml


ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "artifacts"
DEFAULT_OUTPUT = ARTIFACTS / "on-device/ocr"
MANIFEST_PATH = ROOT / "config/on_device_ocr_models_v1.json"
BLOCK_SIZE = 4 * 1024 * 1024


def file_matches(path: Path, size: int, digest: str) -> bool:
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest() == digest


def download_block(url: str, first: int, last: int, total_bytes: int) -> bytes:
    request = Request(url, headers={"Range": f"bytes={first}-{last}", "Accept-Encoding": "identity"})
    for attempt in range(5):
        try:
            with urlopen(request, timeout=45) as response:
                expected_range = f"bytes {first}-{last}/{total_bytes}"
                single_response = response.status == 200 and first == 0 and last == total_bytes - 1
                if response.headers.get("Content-Range") != expected_range and not single_response:
                    raise ValueError("Publisher returned an unexpected byte range")
                data = response.read(last - first + 2)
                if len(data) != last - first + 1:
                    raise OSError("Publisher returned an incomplete byte range")
                return data
        except OSError:
            if attempt == 4:
                raise
            time.sleep(2**attempt)
    raise AssertionError("Unreachable retry state")


def acquire(target: Path, url: str, size: int, digest: str, source: Path | None = None) -> Path:
    if file_matches(target, size, digest):
        return target
    pending = target.with_suffix(target.suffix + ".pending")
    if source is not None and source.exists():
        if not file_matches(source, size, digest):
            raise ValueError(f"Local copy does not match the pin for {target.name}")
        shutil.copyfile(source, pending)
    else:
        # Resume completed ranges. A digest check covers the entire file before publication.
        length = pending.stat().st_size if pending.exists() else 0
        if length > size or (length != size and length % BLOCK_SIZE):
            pending.unlink(missing_ok=True)
            length = 0
        with pending.open("ab") as stream:
            for first in range(length, size, BLOCK_SIZE):
                stream.write(download_block(url, first, min(first + BLOCK_SIZE, size) - 1, size))
    if not file_matches(pending, size, digest):
        pending.unlink(missing_ok=True)
        raise ValueError(f"SHA-256 mismatch for {target.name}")
    pending.replace(target)
    return target


def provision(output: Path, copies: Path | None) -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if all(file_matches(output / name, pin["bytes"], pin["sha256"])
           for name, pin in manifest["assets"].items()):
        print(f"Verified existing OCR assets in {output}")
        return

    output.mkdir(parents=True, exist_ok=True)
    cache = output.parent / "ocr-provenance"
    cache.mkdir(exist_ok=True)
    source_profile = json.loads((ROOT / manifest["paddle_profile"]).read_text(encoding="utf-8"))
    for role, model in manifest["models"].items():
        folder = model["publisher_repository"]
        revision = model["revision"]
        base = f"https://huggingface.co/{folder}/resolve/{revision}"
        publisher_files = ("inference.json", "inference.yml")
        paddle_pins = {Path(pin["path"]).name: pin for pin in source_profile["profile"][role]}
        for filename in publisher_files:
            pin = paddle_pins[filename]
            destination = cache / f"{role}-{filename}"
            original = copies / destination.name if copies is not None else None
            acquire(destination, f"{base}/{filename}", pin["length"], pin["sha256"], original)
        asset = f"{role}.onnx"
        pin = manifest["assets"][asset]
        original = copies / asset if copies is not None else None
        acquire(output / asset, f"{base}/inference.onnx", pin["bytes"], pin["sha256"], original)

    with (cache / "recognizer-inference.yml").open("rb") as stream:
        characters = yaml.safe_load(stream)["PostProcess"]["character_dict"]
    text = json.dumps(characters, ensure_ascii=False, separators=(",", ":")) + "\n"
    blob = text.encode("utf-8")
    pin = manifest["assets"]["characters.json"]
    if (len(blob), sha256(blob).hexdigest()) != (pin["bytes"], pin["sha256"]):
        raise ValueError("Derived character dictionary does not match the pin")
    pending = output / "characters.json.pending"
    pending.write_bytes(blob)
    pending.replace(output / "characters.json")
    print(f"Verified OCR models and character dictionary in {output}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="OCR asset directory under artifacts/.")
    parser.add_argument("--copies", type=Path, help="Optional local copies of the publisher files")
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(ARTIFACTS.resolve()):
        parser.error("OCR assets must stay inside artifacts/")
    provision(output, args.copies)


if __name__ == "__main__":
    main()

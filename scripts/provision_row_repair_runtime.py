"""Install local inference assets from the verified row-reconstruction release."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "artifacts"
DEFAULT_OUTPUT = ARTIFACTS / "row-repair-runtime"
sys.path.insert(0, str(ROOT))
from pipeline.proposed.row_repair_runtime import MODEL_SHA256, RESOURCES_SHA256


FROZEN_MODEL_SHA256 = "a219547a0b4a3bb22e04384abcc4132b7c9626e34bb61956167440b4f1fd9dbd"
MODEL_FIELDS = (
    "version", "feature_order", "weights", "calibration", "policy_acceptance_threshold", "resource_sha256",
)


def verified(path: Path, digest: str) -> bytes:
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"Unexpected content in {path.name}.")
    return raw


def install(path: Path, raw: bytes) -> None:
    if path.is_file():
        if path.read_bytes() != raw:
            raise FileExistsError(f"An existing runtime file differs: {path.name}.")
        return
    with path.open("xb") as file:
        file.write(raw)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path, help="Private evaluated row-reconstruction release directory.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Fitted asset directory under artifacts/.")
    args = parser.parse_args()
    directory = args.output.resolve()
    if not directory.is_relative_to(ARTIFACTS.resolve()):
        parser.error("Fitted assets must stay inside artifacts/")
    source = args.release
    original = json.loads(verified(source / "frozen_model_configuration.json", FROZEN_MODEL_SHA256))
    resources = verified(source / "retailer_resources.json", RESOURCES_SHA256)
    model = {name: original[name] for name in MODEL_FIELDS}
    raw_model = (json.dumps(model, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    if sha256(raw_model).hexdigest() != MODEL_SHA256:
        raise ValueError("The local inference model could not be derived without changing its values.")

    directory.mkdir(parents=True, exist_ok=True)
    install(directory / "row_repair_model.json", raw_model)
    install(directory / "retailer_resources.json", resources)
    print(f"Verified private inference assets in {directory}.")


if __name__ == "__main__":
    main()

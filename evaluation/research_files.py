"""Strict, pinned file boundary for offline research stages."""

from dataclasses import MISSING, fields, is_dataclass
from enum import Enum
from fractions import Fraction
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
from types import UnionType
from typing import get_args, get_origin, get_type_hints

from evaluation.manifest_schema import EvaluationManifest, FittingExclusionEvidenceState, PartitionRole
from evaluation.reference_intake_v1 import finalized_reference
from evaluation.reference_schema import serialize_reference_collection
from evaluation.research_runner_v0 import FrozenPredictions, OcrInput, canonical_bytes, source_digest
from pipeline.contracts import ReceiptSourceEvidence


def digest(raw):
    return sha256(raw).hexdigest()


def checked_path(path):
    """Keep the sealed source-test tree out of every workflow file open."""
    path = Path(path).resolve()
    parts = tuple(part.casefold() for part in path.parts)
    if any(parts[i:i + 2] == ("sroie2019", "test") for i in range(len(parts))):
        raise ValueError("Protected SROIE source-test data is outside this entry point.")
    return path


def pin_bytes(pin):
    if type(pin) is not dict or set(pin) != {"path", "sha256"}:
        raise ValueError("Each file pin requires path and sha256.")
    expected = pin["sha256"]
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("Each file needs an independently supplied SHA-256 digest.")
    try:
        raw = checked_path(pin["path"]).read_bytes()
    except FileNotFoundError:
        raise ValueError("A required pinned input file is missing.") from None
    if digest(raw) != expected:
        raise ValueError("Pinned input SHA-256 differs from the supplied identity.")
    return raw


def _pairs(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate JSON member.")
    return result


def _reject_number(_):
    raise ValueError("Nonfinite JSON number.")


def read_json(pin):
    return json.loads(pin_bytes(pin).decode("utf-8"), object_pairs_hook=_pairs,
                      parse_constant=_reject_number)


def decode(kind, value):
    """Decode the existing dataclasses without bypassing their validators."""
    if kind is Fraction:
        if type(value) not in (str, int):
            raise ValueError("Rational values require exact strings or integers.")
        return Fraction(value)
    if get_origin(kind) is UnionType:
        alternatives = get_args(kind)
        if value is None and type(None) in alternatives:
            return None
        variants = [item for item in alternatives if item is not type(None)]
        for member in variants:
            if type(value) is member:
                return value
        if len(variants) == 1:
            return decode(variants[0], value)
        raise ValueError("Input does not match an allowed value type.")
    if get_origin(kind) is tuple:
        if type(value) not in (list, tuple):
            raise ValueError("Expected a JSON array.")
        item_types = get_args(kind)
        if len(item_types) == 2 and item_types[1] is Ellipsis:
            return tuple(decode(item_types[0], item) for item in value)
        return tuple(decode(t, item) for t, item in zip(item_types, value, strict=True))
    if isinstance(kind, type) and issubclass(kind, Enum):
        return kind(value)
    if is_dataclass(kind):
        members = {field.name: field for field in fields(kind) if field.init}
        required = {name for name, field in members.items()
                    if field.default is MISSING and field.default_factory is MISSING}
        if type(value) is not dict or not required <= value.keys() <= members.keys():
            raise ValueError(f"Malformed {kind.__name__} members.")
        hints = get_type_hints(kind)
        return kind(**{name: decode(hints[name], item) for name, item in value.items()})
    if kind is float and type(value) in (int, float) and isfinite(value):
        return value
    if type(value) is not kind:
        raise ValueError(f"Expected {kind.__name__}.")
    return value


def read_manifest(pin):
    manifest = decode(EvaluationManifest, read_json(pin))
    counts = {p.role: sum(r.partition_id == p.partition_id for r in manifest.receipts)
              for p in manifest.partitions}
    if (set(counts) != set(PartitionRole) or not all(counts.values())
            or not manifest.alignment_subset or not manifest.fitting_exclusion_evidence
            or manifest.fitting_exclusion_evidence.state is not
            FittingExclusionEvidenceState.INDEPENDENTLY_VERIFIED):
        raise ValueError("Finalized grouped membership and verified alignment fitting exclusions are required.")
    if counts[PartitionRole.TRAINING] <= len(manifest.alignment_subset.receipt_ids):
        raise ValueError("Training requires fitting receipts outside the alignment subset.")
    return manifest


def read_references(pin):
    raw = pin_bytes(pin)
    records = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_reject_number)
    if type(records) is not list or not records:
        raise ValueError("Finalized independently adjudicated references are required.")
    references = tuple(finalized_reference(record) for record in records)
    if raw != serialize_reference_collection(references).encode("utf-8"):
        raise ValueError("Reference input must use the canonical finalized slice serialization.")
    return references


def read_ocr(pin, eligible, *, authorized_hashes=None):
    records = read_json(pin)
    if (type(records) is not dict or set(records) != set(eligible)
            or any(type(record) is not dict or set(record) != {"approved_sha256", "source"}
                   for record in records.values())):
        raise ValueError("OCR packages must cover exactly the approved cohort and partition.")
    hashes = {key: record["approved_sha256"] for key, record in records.items()}
    if authorized_hashes is not None and digest(canonical_bytes(hashes)) != authorized_hashes:
        raise ValueError("The OCR package identities differ from the held-out freeze.")
    inputs = []
    for key, record in sorted(records.items()):
        source = decode(ReceiptSourceEvidence, record["source"])
        if source.receipt_id != key or source_digest(source) != hashes[key]:
            raise ValueError("The source package does not match its OCR identity.")
        inputs.append(OcrInput(source, hashes[key]))
    return tuple(inputs)


def write_artifact(folder, name, record):
    raw = record if isinstance(record, bytes) else canonical_bytes(record)
    path = checked_path(folder) / name
    FrozenPredictions(raw).write_new(path)
    return {"path": str(path), "sha256": digest(raw)}

"""Stage the adopted source-train pilot from custodian-supplied metadata only."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re


_SOURCE_ID = re.compile(r"X[0-9]+", re.ASCII)
_SHA256 = re.compile(r"[0-9a-f]{64}", re.ASCII)


def select_pilot(plan: dict, *, assisted_screen: bool = False) -> dict:
    if plan.get("schema") != "pantryproof-sroie-pilot-plan-v1":
        raise ValueError("Expected the adopted source-train pilot plan.")
    release = plan["release_id"]
    seed = plan["seed"]
    roles = [*plan["reviewers"], plan["adjudicator"]]
    if not isinstance(release, str) or not release or not isinstance(seed, str) or not seed:
        raise ValueError("The custodian must freeze the release, seed and three independent role assignments.")
    if assisted_screen:
        if roles != [None, None, None]:
            raise ValueError("An assisted screen must keep independent human roles unassigned.")
    elif len(roles) != 3 or not all(isinstance(role, str) and role.strip() for role in roles) or len(set(roles)) != 3:
        raise ValueError("The custodian must freeze the release, seed and three independent role assignments.")
    if not all(isinstance(plan.get(key), str) and plan[key].strip() for key in (
        "release_use_reference", "pilot_access_reference", "source_train_allowlist_reference",
        "duplicate_protection_reference", "restricted_storage_reference", "retention_reference",
    )):
        raise ValueError("Use the existing release, image-only access and custody decisions for the pilot.")

    by_id = {}
    for entry in plan["source_train_allowlist"]:
        source_id = entry["source_id"]
        image_digest = entry["sha256"]
        if (not isinstance(source_id, str) or _SOURCE_ID.fullmatch(source_id) is None
                or entry["relative_path"] != f"train/img/{source_id}.jpg"
                or not isinstance(image_digest, str) or _SHA256.fullmatch(image_digest) is None or source_id in by_id):
            raise ValueError("Allowlist must bind unique source-train JPEG identities and SHA-256 digests.")
        by_id[source_id] = entry
    if not by_id:
        raise ValueError("The authorized source-train allowlist is empty.")

    # Each verified exact-image digest defines one component. A source-test-linked
    # or otherwise protected ID protects every source-train alias of that digest.
    protected = set(plan["cross_split_train_ids"]) | set(plan["additional_quarantined_train_ids"])
    protected_digests = set(plan["protected_image_sha256"])
    if any(not isinstance(value, str) or _SHA256.fullmatch(value) is None for value in protected_digests):
        raise ValueError("Protected image hashes must come from the approved duplicate evidence.")
    groups = {}
    for source_id, record in by_id.items():
        groups.setdefault(record["sha256"], []).append(source_id)
    for left, right in plan["known_within_train_pairs"]:
        if left in by_id and right in by_id and by_id[left]["sha256"] != by_id[right]["sha256"]:
            raise ValueError("Allowlist bytes contradict the known within-train duplicate inventory.")
        if left in protected or right in protected:
            protected.update((left, right))

    representatives = []
    held = []
    for image_digest, members in groups.items():
        members.sort()
        if image_digest in protected_digests or protected.intersection(members):
            held.extend({"source_id": item, "reason": "PROTECTED_COMPONENT"} for item in members)
        else:
            representatives.append(members[0])
            held.extend({"source_id": item, "reason": "EXACT_DUPLICATE_ALIAS", "representative": members[0]}
                        for item in members[1:])

    def ordering(source_id):
        qualified = f"{release}/train/{source_id}"
        return sha256(f"{seed}\n{qualified}".encode("utf-8")).hexdigest(), source_id

    ordered = sorted(representatives, key=ordering)
    if not ordered:
        raise ValueError("The approved pilot allowlist has no unprotected representatives.")
    selected = ordered[:30]
    return {
        "schema": "pantryproof-sroie-pilot-draw-v1",
        **({"review_mode": "ASSISTED_PRELIMINARY_SCREEN"} if assisted_screen else {}),
        "release_id": release,
        "seed": seed,
        "pilot_access_reference": plan["pilot_access_reference"],
        "source_train_allowlist_reference": plan["source_train_allowlist_reference"],
        "plan_sha256": sha256(json.dumps(plan, sort_keys=True, separators=(",", ":"),
                                          ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest(),
        "representative_count": len(ordered),
        "unselected_representatives": ordered[30:],
        "held": sorted(held, key=lambda record: record["source_id"]),
        "selected": [{**by_id[item], "review_id": f"pilot-{i:02d}"} for i, item in enumerate(selected, 1)],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, help="Completed plan in approved restricted custody")
    parser.add_argument("output", type=Path, help="New restricted output path for the custodian")
    parser.add_argument("--assisted-screen", action="store_true",
                        help="Draw for a preliminary assisted screen while independent human roles are pending")
    args = parser.parse_args()
    project = Path(__file__).resolve().parents[1]
    plan, output = args.plan.resolve(), args.output.resolve()
    allowed = tuple((project / "data" / name).resolve() for name in ("working", "private", "annotations"))
    if any(path.suffix != ".json" or not path.is_relative_to(project)
           or not any(path.is_relative_to(root) for root in allowed) for path in (plan, output)):
        parser.error("Use approved, ignored data/working, data/private or data/annotations JSON paths.")
    draw = select_pilot(json.loads(plan.read_text(encoding="utf-8")), assisted_screen=args.assisted_screen)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(draw, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()

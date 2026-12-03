"""Checkpoint source-train SROIE evidence triage against the frozen pilot."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parents[1]
WORKING = ROOT / "data/working"
TRAIN = ROOT / "data/SROIE2019/train"
DESTINATION = WORKING / "sroie_census_screen_v1.json"
VERSION = "source-train-transcript-triage-v1"
RETAIL = re.compile(r"99 SPEED|AEON|CASH\s*&\s*CARRY|\bMART\b|VALUE.MART|PASAR\s*(?:AYA|RAYA|MINI)|(?:MINI|FRESH) MARKET|GROCER|KEDAI RUNCIT|HYPERMARKET|MYNEWS|FAMILYMART|ECO.SHOP|HAPPY SNACKS|MEGAH RETAIL|YAM FRESH|THE STORE")
FOOD_SERVICE = re.compile(r"REST[AO]?RAN[T]?|\bCAFE\b|KOPITIAM|\bCOFFEE CO\b|DOMINO.S|NANDO.S|JAPANESE CUISINE|UNIHAKKA|GERBANG ALAF|GOLDEN ARCHES|\bPAPPARICH\b|\bTEALIVE\b|\bTHE TOAST\b|KITCHENETTE|KITCHEN SDN|NOODLE HOUSE|BASKIN.ROBBINS|\bBISTRO\b|COFFEE BEAN|\bMENTAI\b|\bWARAKUYA\b|BANH MI")
OTHER_RETAIL = re.compile(r"HARDWARE|STATIONERY|STATIONERS|BOOKSTORE|POPULAR BOOK|IKANO HANDEL|MR\s*\.?\s*D\s*\.\s*I\s*\.\s*Y|PHARMACY|FARMASI|PERSONAL CARE|FURNISHING|PRINT EXPERT|ADVERTISING|ELECTRICAL|TONYMOLY|MACHINERY|FLORIST|\bPAPAN YEW CHUAN\b|PACKAGING|\bLIGHTROOM GALLERY\b|TELECOMMUNICATIONS|\bGOLDEN KEY MAKER\b|\bBEST DENKI\b")
ITEM = re.compile(r"\b(?:BERAS|RICE\s+\d+\s*KG|OATS?|CEREAL|FLOUR|TEPUNG|GULA|SUGAR|GARAM|SALT|MINYAK MASAK|COOKING OIL|MARGAR(?:INE|IN)|PLANTA|BUTTER|WHOLEMEAL|MASSIMO|GARDENIA|BREAD|ROTI|BISCUITS?|BISKUT|CRACKERS?|KISMIS|RAISINS?|SUSU|MILK|YOGH?URT|SOY[AB]? MILK|TOFU|T[AO]U[FK]U|CHEESE|\bEGGS?\b|TELUR|FRUIT|BANANA|APPLE|MANGO|ORANGE|LEMON|VEGETABLES?|SAYUR|SEAFOOD|BEBOLA IKAN|FISH BALL|SARDIN(?:ES?)?|FRIED DACE|CANNED|CUP NOODLES|INSTANT NOODLES|SEDAAP|MAGGI|BIHUN|NOODLES|CHOCOLATE|KIT\s*KAT|LINDT|HERSHEY|MILO|NESCAFE|POKKA|100 PLUS|COCA COLA|COKE|TWISTIES|MISTER POTATO|SPRIT[E]|MINERAL WATER|ICE CREAM|KICAP|SOS CILI|OYSTER SAUCE|CHILI SAUCE|PEANUT|INDOMIE|WAFERS?|POTATO CHIPS|TOBLERONE|BERYLS|CADBURY)\b")
NONFOOD = re.compile(r"\b(?:TOILET ROLL|TISSUE|PAPER|TONER|INK CARTRIDGE|CANON|PEN|PENCIL|STAPLER|NOTEBOOK|FILE FOLDER|BROOM|MOP|HANGER|PADLOCK|SCREW|BOLT|HINGE|PLYWOOD|CEMENT|SCRAPER|ROLLER|DRILL|PIPE|WASHER|WRENCH|BASIN|SPONGE|BAG|PAIL|FURNITURE|SOAP|SHAMPOO|CREAM|LIPSTICK|MEDICINE|VITAMIN|MASK|CABLE|CHARGER|PLASTIC|TUBE|TABLEWARE|ENVELOPE)\b")
ADMIN = re.compile(r"(?:^|\b)(?:SDN\b|ADDRESS|TEL\b|PHONE|FAX|WWW\b|FACEBOOK|CASHIER|SERVED BY|LOYALTY|CARD NO|GST\b|INVOICE|TERMINAL|THANK YOU|PLEASE VISIT|RETURNABLE|TOTAL|SUBTOTAL|REG NO|CHANGE)\b")
LOCATION = re.compile(r"\b(?:MALAYSIA|KUALA LUMPUR|SELANGOR|JOHOR|PENANG|PULAU PINANG|PERAK|SARAWAK|SABAH|KELANTAN|TERENGGANU|PAHANG|KEDAH|PERLIS|MELAKA|NEGERI SEMBILAN|PUTRAJAYA)\b")


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def normalize(value: str) -> str:
    return " ".join(value.upper().split())


def source_text(source_id: str, layer: str) -> bytes:
    if not re.fullmatch(r"X[0-9]+", source_id) or layer not in {"box", "entities"}:
        raise ValueError("Expected a frozen SROIE source-train text identity.")
    directory = (TRAIN / layer).resolve()
    file = (directory / f"{source_id}.txt").resolve()
    if directory.parent != TRAIN.resolve() or file.parent != directory:
        raise ValueError("Source-train evidence left its custody directory.")
    return file.read_bytes()


def triage(item: dict) -> dict:
    source_id = item["source_id"]
    row = {**item, "evidence_mode": "RELEASED_SOURCE_TRAIN_TRANSCRIPT_TRIAGE",
           "independent_reviewer_status": "PENDING", "positive_purchased_rows": None}
    try:
        transcript = source_text(source_id, "box")
        entity_data = source_text(source_id, "entities")
        entities = json.loads(entity_data.decode("utf-8-sig"))
        boxes = [(i, normalize(text.split(",", 8)[8]))
                 for i, text in enumerate(transcript.decode("utf-8-sig").splitlines(), 1)
                 if text.count(",") >= 8]
        if not boxes or not isinstance(entities, dict):
            raise ValueError("Missing released evidence.")
    except (OSError, ValueError) as error:
        return {**row, "retailer": None, "preliminary_disposition": "PENDING_ADJUDICATION",
                "transaction_status": "SOURCE_EVIDENCE_UNAVAILABLE", "reason": type(error).__name__}
    retailer = str(entities.get("company", "")).strip() or None
    merchant = normalize(retailer or "")
    raw = "\n".join(text for _, text in boxes)
    food = [(i, t) for i, t in boxes if ITEM.search(t) and not ADMIN.search(t)]
    other = [(i, t) for i, t in boxes if NONFOOD.search(t) and not ADMIN.search(t)]
    retail = RETAIL.search(merchant)
    service = FOOD_SERVICE.search(merchant)
    location = sorted(set(LOCATION.findall(normalize(str(entities.get("address", ""))))))
    if re.search(r"THIS IS NOT A RECEIPT|PREPAY CHIT|\bVOIDED TRANSACTION\b", raw):
        status, reason = "NON_PURCHASE_OR_RETURN", "EXPLICIT_NON_COMPLETED_SALE_MARKER"
    elif "GARDENIA BAKERIES" in merchant and "ADJUSTMENT NOTE" in raw:
        status, reason = "SUPPLIER_ADJUSTMENT", "RELEASED_SUPPLIER_ADJUSTMENT_MARKER"
    elif service and not retail:
        status, reason = "FOOD_SERVICE", "FOOD_SERVICE_MERCHANT_EVIDENCE"
    elif retail and food:
        status, reason = "GROCERY_RETAIL_TRANSACTION", "RETAIL_AND_PRINTED_GROCERY_CUES"
    elif (OTHER_RETAIL.search(merchant) or retail) and other and not food:
        status, reason = "OTHER_RETAIL", "NON_PANTRY_PRODUCT_CUES_WITHOUT_IDENTIFIED_GROCERY"
    else:
        status, reason = "UNDETERMINED", "IMAGE_REVIEW_NEEDED_FOR_ITEM_OR_SALE_SCOPE"
    disposition = ("GROCERY_CANDIDATE_UNVERIFIED" if status == "GROCERY_RETAIL_TRANSACTION" else
                   "PENDING_ADJUDICATION" if status == "UNDETERMINED" else "PRELIMINARY_EXCLUDE")
    return {
        **row, "retailer": retailer, "country_status": "MALAYSIAN_PLAUSIBLE_PENDING" if location else "UNKNOWN",
        "released_locality_cues": location, "transaction_status": status,
        "preliminary_disposition": disposition, "reason": reason,
        "pantry_line_status": "TRANSCRIPT_CUE_UNVERIFIED" if food else "UNRESOLVED",
        "grocery_cue_box_ordinals": [i for i, _ in food], "nonfood_cue_count": len(other),
        "box_sha256": digest(transcript), "entity_sha256": digest(entity_data),
    }


def census_inputs() -> tuple[dict, list[dict]]:
    draw_data = (WORKING / "sroie_pilot_draw_v1.json").read_bytes()
    plan = json.loads((WORKING / "sroie_pilot_plan_v1.json").read_bytes())
    draw = json.loads(draw_data)
    pilot_data = (WORKING / "sroie_pilot_eligibility_screen_v1.json").read_bytes()
    pilot = json.loads(pilot_data)
    if (draw["plan_sha256"] != digest(json.dumps(plan, sort_keys=True, separators=(",", ":"),
                                                  ensure_ascii=False, allow_nan=False).encode())
            or pilot["draw_sha256"] != digest(draw_data)):
        raise ValueError("Pilot evidence does not bind to its frozen draw and plan.")
    by_id = {r["source_id"]: r for r in plan["source_train_allowlist"]}
    protected = {r["source_id"] for r in draw["held"]}
    protected_digests = set(plan["protected_image_sha256"])
    pilot_ids = {r["source_id"] for r in pilot["assessments"]}
    remaining_ids = draw["unselected_representatives"]
    if (pilot_ids != {r["source_id"] for r in draw["selected"]}
            or len(set(remaining_ids)) != len(remaining_ids)
            or (pilot_ids | set(remaining_ids)) & protected or pilot_ids & set(remaining_ids)
            or (pilot_ids | set(remaining_ids) | protected) != by_id.keys()
            or any(by_id[k]["sha256"] in protected_digests for k in remaining_ids)):
        raise ValueError("Census would overlap pilot or protected membership.")
    return {
        "version": VERSION, "release_id": draw["release_id"], "draw_sha256": digest(draw_data),
        "pilot_screen_sha256": digest(pilot_data), "pilot_screened": len(pilot_ids),
        "remaining_representatives": len(remaining_ids),
    }, [by_id[k] for k in remaining_ids]


def run(batch_size: int, max_batches: int | None) -> None:
    identity, population = census_inputs()
    if DESTINATION.exists():
        state = json.loads(DESTINATION.read_bytes())
        if state["identity"] != identity or [r["source_id"] for r in state["records"]] != [
            r["source_id"] for r in population[:len(state["records"])]
        ]:
            raise ValueError("Checkpoint is from another census or is not a valid completed prefix.")
    else:
        state = {"identity": identity, "batches": [], "records": []}
    start = len(state["records"])
    for batch, offset in enumerate(range(start, len(population), batch_size)):
        if max_batches is not None and batch >= max_batches:
            break
        records = [triage(r) for r in population[offset:offset + batch_size]]
        state["records"].extend(records)
        state["batches"].append({"start": offset, "end": len(state["records"]), "records": len(records)})
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=WORKING,
            prefix=DESTINATION.stem + "-", suffix=".tmp", delete=False,
        ) as stream:
            replacement = Path(stream.name)
            try:
                json.dump(state, stream, indent=2, ensure_ascii=False, allow_nan=False)
                stream.write("\n")
                stream.close()
                replacement.replace(DESTINATION)
            finally:
                stream.close()
                replacement.unlink(missing_ok=True)
        print(f"Checkpoint {len(state['records'])}/{len(population)}", flush=True)
    print(json.dumps(dict(Counter(r["preliminary_disposition"] for r in state["records"])), sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-size", type=int, default=50)
    parser.add_argument("--max-batches", type=int)
    args = parser.parse_args()
    if args.batch_size < 1 or (args.max_batches is not None and args.max_batches < 1):
        parser.error("Batch arguments must be positive.")
    run(args.batch_size, args.max_batches)

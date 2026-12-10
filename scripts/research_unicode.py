"""Private stdio worker for the approved Unicode description normalizer."""

import json
from pathlib import Path
import sys
import unicodedata

def main():
    if sys.version_info[:3] != (3, 14, 4) or unicodedata.unidata_version != "16.0.0":
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from evaluation.research_alignment_v1 import normalize_description

    print("16.0.0", flush=True)
    for line in sys.stdin:
        try:
            result = normalize_description(json.loads(line))
        except (TypeError, ValueError):
            result = None
        print(json.dumps(result, ensure_ascii=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

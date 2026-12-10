"""Bind the existing matcher to the approved UCD without moving the date graph."""

from contextlib import contextmanager
from functools import lru_cache
import json
from pathlib import Path
from subprocess import DEVNULL, PIPE, Popen, TimeoutExpired

from evaluation import research_alignment_v1 as alignment, research_comparison_v1 as comparison


@contextmanager
def unicode_matcher(executable):
    root = Path(__file__).resolve().parents[1]
    original = (alignment.normalize_description, comparison.normalize_description, comparison.UNICODE_PROFILE)
    with Popen([str(Path(executable).resolve()), "-B", str(root / "scripts/research_unicode.py")],
               cwd=root, stdin=PIPE, stdout=PIPE, stderr=DEVNULL, text=True, encoding="ascii") as worker:
        try:
            profile = worker.stdout.readline().strip()
            if profile != "16.0.0":
                raise ValueError("Matching requires the approved CPython 3.14.4 / Unicode 16.0.0 worker.")

            @lru_cache(maxsize=8192)
            def normalize(value):
                worker.stdin.write(json.dumps(value, ensure_ascii=True) + "\n")
                worker.stdin.flush()
                reply = worker.stdout.readline()
                if not reply:
                    raise ValueError("The Unicode normalization worker exited.")
                result = json.loads(reply)
                if type(result) is not str:
                    raise ValueError("Invalid or empty normalized description.")
                return result

            alignment.normalize_description = comparison.normalize_description = normalize
            comparison.UNICODE_PROFILE = profile
            yield profile
        finally:
            alignment.normalize_description, comparison.normalize_description, comparison.UNICODE_PROFILE = original
            worker.stdin.close()
            try:
                worker.wait(timeout=5)
            except TimeoutExpired:
                worker.kill()
                worker.wait()

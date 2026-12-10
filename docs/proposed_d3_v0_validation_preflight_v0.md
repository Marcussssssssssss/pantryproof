# D3/V0 validation preflight V0

Task `D3_V0_PREFLIGHT_SLICE_01`, 12 November 2026.

## Scope and verified baseline

Historical branch `feature/self-correction`, HEAD `beec59668960f8f26ae087e0ea67910a0ebb2d8c`, clean index and worktree before edits. The branch was one local commit ahead of cached `origin/feature/self-correction`. All three authorized destinations were absent.

Design 02 §6.3 proposed `bounded_feature_validation_v1` names for a later permit and expressly marked them unauthorized. This task uses only the three explicitly authorized `d3_v0_validation_preflight_v0` source, test and documentation paths. No Design 02 text or existing contract was edited.

| Evidence | Raw SHA-256 |
| --- | --- |
| Design 02 (restricted design evidence) | `EA252016C610E08564A86FE710CAA5EB78A75A4DAC428EA0AC9C76D4C1C193D5` |
| Design 01 (restricted design evidence) | `F0CF0087E16768A005D54A46440E3FA4E5566DF2AEBCFB1268D2318F1C1791FD` |
| D2 R-04/R-05 (restricted design evidence) | `73A990100C0B54C185DC2E112B81E01ED8ADF8DF5C568E93FF5E3FA97259A6E0` |
| [Contract V0](https://github.com/Marcussssssssssss/pantryproof/blob/beec59668960f8f26ae087e0ea67910a0ebb2d8c/pipeline/contracts.py) | `EFC2F5F3AE386DDA91278AEF3AD5998D2D4E285ECAE3EFEBBC28DF1F870265CA` |
| [Shared proposed contracts](https://github.com/Marcussssssssssss/pantryproof/blob/beec59668960f8f26ae087e0ea67910a0ebb2d8c/pipeline/proposed/contracts.py) | `A6439E82CECE7A25C67AC52CCA2C0D42E3B6EEADF4424ECDDB62EAAC8FCB40E9` |
| V0 feature construction, `pipeline/proposed/feature_construction.py` (historical bytes identified by the recorded digest) | `EB8AF813BBD6F03B88628D2BD2A22537DBC580A16512173046C278986FC9A025` |
| [Candidate identity](https://github.com/Marcussssssssssss/pantryproof/blob/beec59668960f8f26ae087e0ea67910a0ebb2d8c/pipeline/proposed/candidate_identity.py) | `5E8250C445E683FAE29D29836EBE06041C060547308D5239A3503246E19AF119` |
| [Pinned B3 module](https://github.com/Marcussssssssssss/pantryproof/blob/beec59668960f8f26ae087e0ea67910a0ebb2d8c/pipeline/baseline_b3.py) | `F417CA5158AF5FCB0A0F5757A01E75B708F59A07BC358D93A7EB7EF04C4ABB4E` |
| [Preflight module](https://github.com/Marcussssssssssss/pantryproof/blob/52711df1be230ff5c0d068dab0f10696498fc151/pipeline/proposed/d3_v0_validation_preflight_v0.py) | `16FD72CABC4F998F4853973A8EF4D378826C3CCD1444B2298CCEDBD75C535605` |
| [Synthetic tests](https://github.com/Marcussssssssssss/pantryproof/blob/52711df1be230ff5c0d068dab0f10696498fc151/tests/test_proposed_d3_v0_validation_preflight_v0.py) | `1C2377161C78055C70F0158B0F753435B065F79B60A28763B8FE0E7EBD38FE99` |

Design 02 confirms that the current V0 validator uses stored deduplication results through candidate identity. The traced route does not rerun B3 date parsing. D1 public reconstruction is a different route and may parse stored date bodies. The prototype calls neither route.

## API and admitted shapes

`preflight_d3_v0_shape(value, *, limits: PreflightLimitsV0) -> PreflightUsageV0` is an isolated storage inspector. The returned occurrence, maximum depth, UTF-8 and logical work counts apply to that call only. Success says nothing about how the inspected graph was created, whether a prior constructor ran within budget or whether a legacy contract accepts the fields. There is no exported integration, proof token, prior-validation flag or result cache.

| Exact class | Declared stored fields in traversal order |
| --- | --- |
| `Point` | `x`, `y`, both exact native int or finite float. |
| `OcrSourceToken` | `receipt_id`, `token_id`, `original_text` exact strings, `polygon` exact tuple of `Point`, `raw_confidence` exact native int or finite float or None. |
| `SourceCharacterSpanV1` | `token_id`, `start`, `end`, `text`, `record_version`. Offsets are exact int. The other fields are exact strings. |
| `PreflightProbeV0` | Synthetic scratch record with `text`, `number`, `children`, `_capture`. Both text fields are exact strings. Number is exact native int or finite float or None. Children is an exact tuple of any admitted record classes. The private field must exist. |

The real record schemas capture pinned slot descriptors from known classes. No `__post_init__` or arbitrary instance accessor runs. The scratch record uses a pinned `__dict__` descriptor and requires an exact builtin dict with no unexpected keys. Its length is checked first and every key is type- and name-checked before any field lookup. A foreign key, dictionary subclass or unexpected name fails without calling its equality, hash, representation or iterator. Missing fields are refused. Nothing initializes, repairs or writes caller records. Profile values use pinned slots, exact integers in the range through `2**31 - 1`, and a lower bound of zero for depth and one for the other limits. These limits are synthetic profile values and an integer ceiling, with no operational default.

Admission checks structure and scalar representation only. It does not validate ID contents, schema version semantics of existing records, span arithmetic, receipt membership, geometry cardinality, confidence intervals, provenance or source consistency. A real class can pass preflight and still fail its legacy validator. Only three of Design 02's 76 existing record classes are covered, with 12 of the 561 declared fields. No legacy private capture or positional Any payload is admitted. All 73 remaining classes, their 549 fields, the 45 enum families and complete V0 aggregate remain outside this slice.

## Numeric handling and work reservations

- Native integers use builtin `int.bit_length` after an exact-type check and before conversion or arithmetic. The limit counts magnitude bits, so both signs use the same width. Zero uses zero bits. Offset fields do not accept floats. Bool and numeric subclasses fail without conversion.
- Native float handling checks finiteness after an exact-type check. Values are never changed. None is allowed only in the declared optional numeric fields. Signed zero remains stored as supplied.
- Any existing exact Decimal encountered in a numeric field produces `UNSUPPORTED_SCALAR`. No coefficient/exponent inspection, `as_tuple`, representation, conversion, comparison or arithmetic is attempted. Finite small-looking values are also rejected. This does not demonstrate safe admission of old Decimal values. Future controlled construction could bound sign, coefficient digits and exponent before Decimal construction, then retain exact references under the same owned, quiescent validation scope. No such construction or registration was implemented here.

| Meter | Checked or reserved work |
| --- | --- |
| `max_depth`, `max_occurrences` | Iterative ordered DFS. Root depth 0, each field or tuple edge adds one. Each reached record, tuple and scalar, including None, charges one occurrence. Every acyclic alias occurrence counts. Active-path identity detects cycles before descent. No tuple is copied or expanded up front. |
| `max_codepoints`, `max_utf8_bytes` | Check exact string length before slicing. Check cumulative byte limit against the code-point lower bound, then strict UTF-8 in chunks of at most 256 code points. Each encoded chunk uses at most 1,024 bytes. Reject malformed Unicode and charge actual aggregate bytes per occurrence. |
| `max_int_bits` | Check exact native magnitude before any conversion. The prototype performs no arithmetic on supplied numeric values. |
| `max_work_units` | Reserve one unit per admitted visit before scalar handling or descent, one per inspected scratch key before comparison, and one per code point in each chunk before slicing or encoding. Small fixed dispatch/iterator work can precede node reservation. A path uses linked segments and is rendered only on failure. Units model the specified work, with no cumulative memory, native allocation or timing guarantee. |

No new legacy record is reconstructed. Unicode normalization, edit distance, canonical encoding, hashing and legacy allocation are not performed and have no executable reservation in this slice. A future boundary needs separately reviewed pre-work reservations for normalized text and intermediates, DP cells and live rows, canonical text/bytes and hashes, numeric derived work, and logical live records/tuple slots. Unknown record shapes and unsupported numeric representations fail closed here. Quiescent input, trusted class definitions and a trusted interpreter are preconditions. This function does not freeze aliases against concurrent mutation.

## First failure

1. Check exact limits type, required storage and fixed field-order scalar ranges. Root/field messages carry only a typed code, declared schema path and, for resource errors, limit field.
2. Traverse in the declared depth-first order. On each reached record/tuple check exact structure, then active-path cycle, before depth, occurrence and work reservation. Thus a cycle on the reached edge wins over depth. Unknown records use `UNSUPPORTED_RECORD`, incorrect tuple/point contexts `INVALID_STRUCTURE`.
3. On the scratch record's expansion check storage type and fixed maximum width. Inspect all keys in stored dictionary iteration order before any lookup, reserving each key inspection. An unexpected key reports `UNEXPECTED_FIELD` at the record path. Then read fields in schema order. A missing slot or key produces `MISSING_FIELD` at that field.
4. For scalars, the visit budget precedes domain validation. Enforce exact type, then bit length or code points and byte lower bound as applicable. For each text chunk, work reservation precedes strict encoding, and exact byte charging follows it. The first reached failure wins. This allows a lower-bound resource failure to win over malformed Unicode that has yet to be inspected. No partial usage result is returned.

## Synthetic verification and preservation

Only the authorized new test file ran, with pinned CPython `3.13.7 (tags/v3.13.7:bcee1c3, Aug 14 2025, 14:15:11) [MSC v.1944 64 bit (AMD64)]`, Unicode `15.1.0`, pytest `9.0.3`.

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$env:PYTEST_ADDOPTS = ''
& '.\.venv\Scripts\python.exe' -B -m pytest -p no:cacheprovider -o 'addopts=' -q tests/test_proposed_d3_v0_validation_preflight_v0.py
```

**28 passed, 0 failed, 0 errors, 0 skipped**, exit 0, pytest reported 0.28 seconds. Coverage includes exact type and hostile dispatch rejection, missing and unexpected captures, typed size and work precedence, cycles and repeated aliases, strict malformed Unicode, native bit/float domains and Decimal refusal. Exact admitted leaf shells were constructed without running their validators. Tripwires on the legacy token, span and V0 validators did not fire. No other suite ran.

The 147-entry protected fingerprint matched before and after work. It covers 139 tracked non-data files, three Git metadata files, the pinned interpreter launcher and environment configuration, and the three design/evidence files. Aggregate SHA-256 over ordered path, byte size, modification ticks and raw SHA-256 `D3EC6E03A81B5613629A916BB6879A6EF5BCA486962C5B385DABBA60B72C228D`. Tracked and cached diff whitespace checks passed. The only repository changes are the three untracked authorized files. No pytest cache or slice bytecode was created. No Git mutation, real data, D2 activation or integration occurred.

## Remaining integration gates

This prototype cannot admit any complete legitimate `FeatureConstructionResultV0`. The remaining graph includes private captures, full discarded/overflow lineage, V2 and eligible-only feature records, and opaque Decimal leaves. Passing synthetic preflight tests supplies neither a metered V0 validator nor proof of equivalence.

The known outer-dispatch refactor would require separately approved changes to `pipeline/proposed/feature_construction.py` and `pipeline/proposed/feature_readiness.py` to call a bounded, context-aware path in place of duplicated operand validation. That step alone leaves the unmetered operand/context/finalization/limit/rank/provenance/identity chain. Full integration additionally requires a producer-owned numeric ingress before Decimal-bearing suspicion, rank and feature records can perform expensive work, a complete approved schema and operation/allocation reservations for every reached step, and per-invariant tests of the once-per-call replay. If only old checks are preserved, no fresh dedup/generation validation is implied. A stronger producer-check policy requires separate approval.

An exact minimal full-route existing-file allowlist remains undecided until the producer ingress and context-aware cuts are selected. Tai must approve shared interface changes, including the V0/readiness changes above and any shared type or operand/V2 boundary change that the final design needs. Leng must approve the numeric and work domains and synthetic proof plan. D2 remains deferred. No scoring, candidate selection, persistence or Android work is authorized by this slice.

`D3_V0_PREFLIGHT_SLICE_01_SYNTHETIC_PASS_WITH_EXACT_LIMITATIONS`

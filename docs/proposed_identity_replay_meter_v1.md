# Proposed identity replay meter V1

D3-S02-ID01, extended by ID02, selects a finite logical ledger around specific operations in
`candidate_identity.py`. Use
`with IdentityReplayMeterScopeV1(profile=explicit_profile) as meter:`
around a trusted synchronous synthetic invocation. The frozen
`IdentityReplayMeterProfileV1` has no budget defaults. Its version is
`identity-replay-meter-v1` and profile identifier is
`pantryproof-d3-s02-id01-logical-v1`. The scope copies validated positive
integer limits. Use `meter.usage()` for a detached copy of the counters.
The cost revision is `id02`. The profile fields, logical units and output
contract are unchanged. ID02 adds reservations to the existing counters,
so usage and budgets from ID01 do not describe the new schedule.

The scope is single-use and bound to the originating thread and task.
Nested selection and reentry are refused. A guarded operation failure leaves
the selected scope failed, so catching the exception does not select the
unmetered route. Meter refusals use `IdentityReplayMeterErrorV1` with a closed
code and, for resource refusal, a fixed limit name. The selection and the
graph must remain quiescent during execution. This is local accounting for
trusted code and sources, not historical authentication or a reusable
admission certificate.

## Reservation rules

- Input preflight admits only exact declared records, enum members, supported
  built-in numbers and exact tuples. A fixed record table uses trusted
  comparison-field slots. The walk uses an explicit stack and detects
  active-path cycles. The scope charges each visit, ancestor check allowance,
  and frame allocation before dispatch. Exact type, arity, depth and size
  checks constrain the walkthrough before larger work starts. An alias under
  another edge is charged again.
- A walked value has weight one per occurrence, plus string code points,
  integer magnitude bits, 64 for finite native floats, enum literal length,
  or an admitted Decimal representation allowance. A two-operand equality
  reserves the sum of the two weights. Tuple membership reserves the tuple
  weight plus the needle weight once per member. The original comparison or
  membership executes only after reservation. Decimal leaves require live
  S01 identity ownership before charging from the scope's admitted
  coefficient and exponent limits. No Decimal representation is inspected.
- The walker reserves seven initial logical slots and six plus five per
  child at each expanded container. A logical slot denotes an explicit
  reference or element position in this schedule. These are cumulative
  reservations, including allocations that are later released.
- Identity JSON reserves exact compact UTF-8 payload length, independently
  counting delimiters, scalar widths and escapes without materializing an
  output. It reserves twice that length for the text and byte buffers and
  three times the length for serialization/encoding work. Hashing reserves
  one invocation and byte-linear work before SHA-256. Legacy JSON and hash
  functions produce the original bytes and IDs. A hash-only limit can be
  reached after encoding, before the hash starts.
- Group and contributing-proposal counts are cumulative across calls to
  derivation. The altered-group tuple is checked before iteration, and each
  group's comparison shape is checked before building c0 or altered
  records. One complete derivation constructs two original records, two
  records per altered group and one contribution audit per proposal.
  Public preparation derives twice and adds the result record. Selected
  constructors, explicit payload and comparison tuples, proposal lists,
  and result publication reserve logical slots at the call sites.
- Identity reconstruction has no sort. The selected candidate ID registry
  and first-appearance span token collection use bounded linear searches
  over exact strings. Those searches use the same key equality and order
  as the legacy dictionary-based forms. Each comparison or membership
  reservation is prepaid. Legacy selection retains the original code paths.

## ID02 permanent c0 constructor reservations

Before either shared constructor executes, the selected route reserves work
and slots for this call shape: one ORIGINAL provenance record with no spans
or optional text, then one ORIGINAL candidate with that single provenance,
no rank and no overflow reason. The first constructor checks five strings,
then the exact source-token tuple via `set(values)`. The second checks six
strings, constructs a one-entry tuple of provenance IDs and uses the same
uniqueness helper. It also checks the provenance receipt, field and candidate
IDs, the permanent c0 ID, and the fixed original-role conditions.
Neither shared constructor is skipped or changed.

The set proof is pinned to GIL-enabled 64-bit CPython 3.13.7 Windows build
`bcee1c3`, with SipHash13 and no small-string cutoff. The selected c0
route checks that pin. The public upstream sources are
[set probing and growth](https://github.com/python/cpython/blob/v3.13.7/Objects/setobject.c),
[entry layout](https://github.com/python/cpython/blob/v3.13.7/Include/cpython/setobject.h),
[Unicode hashing](https://github.com/python/cpython/blob/v3.13.7/Objects/unicodeobject.c)
and [hash implementation](https://github.com/python/cpython/blob/v3.13.7/Python/pyhash.c).
An exact tuple uses the iterable set builder. Every key is exact `str`,
so hashing and equality cannot invoke a caller method or mutate the new
set. It has no deletions. A successful unique insertion can trigger one
resize. Counting every input as distinct maximizes the growth schedule.

Let `n` be the number of input occurrences, `L` the longest key in code
points, and `S` their total length. Count aliases and equal copies in both
`n` and `S`. With current table capacity `T`, the next resize triggers
at `ceil(3(T-1)/5)` distinct insertions. Start at 8 entries and follow
those thresholds up to `n`. The new table is the smallest power of two
strictly above four times the trigger count, or twice the count above
50,000. This evaluates in a bounded growth loop without building a set.

For a power-of-two capacity `T`, at most 13 probe rounds exhaust the
64-bit perturb value. Thereafter `5i+1` visits every base slot in a full
period, so an unused entry is encountered within `T` more rounds.
Each round inspects at most ten entries, or one at capacity 8. Define
`P(T) = (13+T) * (10 if T >= 10 else 1)`. At final capacity `F`,
reserve `n*P(F)` slot inspections for insertion attempts, with an exact
zero- or one-probe allowance for zero or one input. At each resize
reserve the old-table scan, the doubling calculation and
`trigger*P(new_capacity)` clean reinsert probes. Clean reinsertion uses
already stored hashes and compares no keys. Reserve up to two exact-key
comparisons per insertion probe, each with weight `2+2L`, for tables
with at least two input keys. This includes the fast and fallback
comparison paths and makes no assumption about the distribution of hashes.

Set work adds `n + 4S` for iteration and cold hashing, insertion probes,
comparison work, all table initialization, resize work and the final
table scan. The slot ledger charges two slots per entry of every table
including the inline table, plus eight two-slot scratch entries per
resize. The cumulative amount covers simultaneous old and new tables.
The outer constructor reservation adds 27 logical positions for fields
and the two one-entry provenance tuples, strip output bounded by total
checked text length, and work for 11 strip checks, twice their text,
six scalar equality checks and fixed guards. SHA-256 retains its separate
`max_hash_calls` ledger. Set hashes are charged in total work.

For seven one-character constructor strings and one one-character
source key, the independent total is 174 work units (including plan
inspection), 24 comparison units and 71 slots. Two two-character
source keys yield 733 / 528 / 71 with the 8-entry collision allowance.
Five one-character source keys yield 22,767 / 18,024 / 151, including
the 8-to-32 resize and its cleanup and temporary storage. The tests
check these hand-derived values and verify zero shared constructor
calls when the reservation is refused.

ID02 also reserves direct equality guards before comparing candidate
and c0 IDs, receipt/field IDs, normalization/schema/component/record
versions and blocked-classification booleans. The per-scalar weight is
the ID01 weight of one plus bounded width. Bulk fixed guards cover
classification source-kind tests, rule counts, span presence and
reached collection scans. Proposal positions, rule and source strings
inside comparison tuples still use the existing two-operand walk, with
no additional scalar-comparison charge for those same comparisons.

The identity replay ledger covers these logical input-dependent
operations. Fixed interpreter dispatch, object headers, allocator
capacity and exception machinery are outside the logical units.
The meter does not run generation or deduplication aggregate validation.

## Use through provenance

Existing `candidate_provenance` calls the identity result validator and so
reaches this selection without changes to provenance source. Provenance's
own reconstruction, source slicing, encodings, partition comparisons, and
ranking/edit distance remain outside ID01. So do further operand, V2,
readiness and vector checks. No complete S02 validator is exposed.

The next S02 reservation must use each actual parent, even a distinct
value-equal audit that legacy checks before rejecting its parent relationship.
Any S01 ownership lookups needed here consume S01 capacity. A future S02
caller needs the full replay schedule, a fresh CP01 check and a rule to end
the enclosing owned invocation on refusal. This meter neither reserves
CP01 capacity nor changes the accepted helper operations.

## Synthetic test profile and oracles

The test profile supplies depth 32, tuple arity 128, string length 1,024,
integer width 64, Decimal coefficient digits 64 and exponent magnitude 340.
Its cumulative budgets are 256 groups, 1,024 contributions, 500,000
occurrences, 8,000,000 comparison units, 8,000,000 temporary slots, 4,096
records, 1,048,576 canonical bytes, 4,096 hashes and 50,000,000 total work
units. The preimage cap is 16,384 bytes. These are synthetic test inputs.

For two distinct points with coordinates 1 and 2, the comparison reserves
12 work units and traversal reserves 46 slots. Two occurrences of the
same one-string tuple under each operand are charged separately. The
literal payload `["é","x"]` has ten UTF-8 bytes. The focused suite checks
these values independently and observes equality, JSON, hash and
constructor call counts at the refusal boundaries.

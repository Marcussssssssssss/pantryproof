# Proposed provenance replay meter V1

PV01 adds an explicit synthetic scope on the existing altered-candidate
provenance path. Select it on the pinned Windows CPython runtime, inside
the existing identity meter:

```python
with IdentityReplayMeterScopeV1(profile=identity_limits) as identity_meter:
    with ProvenanceReplayScopeV1(profile=provenance_limits) as provenance_meter:
        result = materialize_altered_provenance(identity_preparation=prepared)
        identity_usage = identity_meter.usage()
        provenance_usage = provenance_meter.usage()
```

`ProvenanceReplayProfileV1` requires all limits explicitly and identifies
version `provenance-replay-meter-v1`. The scope copies validated positive
integers. Both usage methods return detached counter copies. There is no
admission certificate, default production profile or activation hook.
PV01 without active ID02 rejects before entering. ID02 can be used alone
and the ordinary route works with neither scope. Scopes have independent
ledgers. Use the owning thread and task, with no nesting of the same
scope kind, reentry, callback, or mutation of the graph during replay.

Meter refusals use `ProvenanceReplayErrorV1`, with a closed code and an
optional limit name. A rejection fails the selected scope even if caught
inside it. The caller should leave the enclosing replay invocation after
any refusal. Foreign task or thread access rejects without affecting the
owning scope. Identity errors retain their original error family and fail
the enclosing provenance operation. Selected diagnostics for an unknown
OCR token omit its private identifier.

## Reached calls and ledger ownership

Both public preparation and result revalidation use
`_derive_materialization()`. It revalidates the actual identity preparation
through ID02, reads the stored generation lineage, indexes original B2
tokens, and materializes each altered group. Revalidation then compares the
stored partition with the rebuilt partition. The public preparation
derives twice because the result constructor revalidates it. Neither
route reruns the generation or deduplication aggregate validators.

ID02 alone charges identity reconstruction and its constructor work.
PV01 charges the shapes and comparisons reached by provenance, including
when provenance compares identity records. Those comparisons are separate
executions from ID02 revalidation. A later PV01 refusal can follow earlier
ID02 work. Owned Decimal leaves in reached comparison operands require
live S01 ownership before a representation allowance can be charged. That
lookup spends S01 capacity. Direct valid provenance materialization does
not create a Decimal or rerun confidence or ratio calculations.

## Pre-operation reservations

| Operation | Input, reservation and dispatch |
| --- | --- |
| Source and lineage | Check exact B2 and source records and the actual token tuple. Charge token, group, contribution and span occurrences before their respective processing loops. Include blocked groups and projected siblings that are discarded if the group blocks. |
| Lookup and grouping | In the selected route, use insertion-order linear tables for tokens, provenance IDs, payload groups, uniqueness and first appearance. Every probe is prepaid at `2 + len(left) + len(right)` comparison units, plus one work unit for the probe. Each inserted or replaced key-value pair reserves three logical slots. Exact strings keep the legacy key equivalence and first appearance order. The default route uses its original dicts and sets. |
| Slice | Validate the actual token, receipt, exact integer type and admitted width. After verifying `0 <= start < end <= len(text)`, reserve `end-start` slice code points, temporary slots and work before slicing. Compare the literal afterward under its own allowance. |
| Payload | For `s` source spans reserve `13+5s` positional slots before creation. Canonical input uses the exact 13-part shape, exact nested tuples and closed scalar types. An iterative preflight counts bytes from array delimiters, signs and integer digits, UTF-8 widths and JSON escapes. No output serialization is needed to check a byte limit. |
| Encode and hash | For length `B`, prepay `B` cumulative canonical bytes, `3B` logical slots, and `4B` work for validation and serialization, including the text and byte buffers. SHA-256 separately reserves one call, `B` bytes of hash work and fixed prefix/digest output allowances. Identity and provenance SHA-256 calls are accounted independently. |
| Selected ordering | Validate exact integer/string keys and reserve five slots per item for keys, the moved list and the returned tuple. With `n` members reserve `n(n-1)/2` comparisons before insertion sorting, plus the corresponding move work. With longest text length `L` and configured integer width `b`, a pair reserves `6+4L+4b` comparison work for tuple equality and ordering. Compare the same keys as legacy sorting and move only strictly greater keys. This produces the same stable order, including equal keys. |
| Partition equality | Walk **both** actual operands using the closed comparison layouts and exact scalar/container types. Charge each occurrence, ancestors and traversal frames before expansion, with active-path cycle refusal. A comparison reserves the sum of both scalar-weighted walks. Repeated references and distinct value-equal copies both count. The existing Python equality runs after reservation and retains early mismatch and identity shortcuts. |
| Shared record construction | Reserve output records and their logical fields before construction. The shared provenance constructor still performs its original uniqueness set. For `n` admitted token keys use a maximum power-of-two table bounded by the ID02 growth rule and reserve at most `n` growths, including scratch, initialization, scans and reinsertion. Each lookup or reinsertion uses the reviewed 64-bit perturb/probe bound. Charge cold key hashing, two possible Unicode comparisons per insertion probe, and worst-case span-token membership against the full tuple. |

The shared set bound assumes the same exact-string, GIL-enabled
64-bit CPython layout verified for ID02. PV01 checks the build, hash
width, algorithm and cutoff before entering. The pinned source is
[CPython setobject.c](https://github.com/python/cpython/blob/v3.13.7/Objects/setobject.c).
PV01 reads the accepted ID02 shape table and pure sizing helpers. The
comparison layouts are copied and extended only for provenance records.
Review these dependencies after a helper or runtime change.

The ledger models cumulative reference slots and byte/character capacity
at reached source operations. It includes slots even when later released.
Interpreter dispatch, object headers, allocator spare capacity and
exception machinery are outside these logical units. The convenience
`shared_provenance` accessor, when used by downstream code, creates a tuple
outside materialization. Ranking, edit distance, limiting, full operand
validation, V2, readiness, vectors and whole-graph resource reservation
remain separate. This scope provides no complete D3 or D2 validator.

## Independent synthetic verification

The tests use actual Contract V0 and proposed records. They check three
slice code points, exact UTF-8 bytes from a hand-written JSON literal,
one full key comparison of six units, 18 units for two operands with
repeated aliases, and three possible ordered comparisons for three
members. Below, exact and above cases use independent expected counts.
On refusal, sentinels verify zero calls to the relevant slice, shared
constructor, encoder, hash, sort or generated partition equality.

Legacy and combined selected executions cover empty/c0, materialized,
blocked, mixed, repeated-token and ordered-union fixtures. They compare
actual records and preserve exact c0 references, canonical member bytes,
IDs, contribution membership and span order. Downstream synthetic replay
includes discarded overflow candidates, an all-ineligible population and
a detached observed audit. Late parent or partition errors retain the
existing rejection. Those counts are measurements of the small fixtures,
not a universal maximum or a production profile.

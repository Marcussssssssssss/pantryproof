# Owned numeric producer V1 — S01

PROVISIONAL_DEVELOPMENT — NOT EVALUATION_FROZEN

REAL_BACKEND_ACTIVATION_NOT_READY

This is an explicitly selected, synthetic-only numerical construction route.
It does not implement complete bounded D3 validation, D2 association, scoring,
calibration, selection, operational configuration approval or authentication.
Existing entry points remain unchanged and use their legacy behavior whenever
no scope has been explicitly entered. No package exports or codecs change.

## Public contract

Directly import `OwnedNumericProfileV1`, `OwnedNumericScopeV1`,
`OwnedNumericErrorV1` and `OwnedNumericErrorCodeV1` from
`pipeline.proposed.owned_numeric_producer_v1`.

All profile fields are mandatory keyword arguments:

- `max_coefficient_digits`, `max_exponent_magnitude`
- `max_recipe_constructions`, `max_recipe_work_units`
- `max_registry_entries`, `max_owner_work_units`
- `max_divisions`, `max_ratio_int_bits`, `max_source_id_codepoints`
- `native_confidence_profile`: an explicit existing `NativeConfidenceProfileV1`

Limits are exact positive integers at most 2**31-1. S01's ratio proof supports
at most 64 integer bits. Nested native limits must fit the enclosing coefficient
and exponent envelope. Both profiles are snapshotted on scope construction.
There are no production defaults. Constructing a scope does not activate it.

```python
with OwnedNumericScopeV1(
    profile=explicit_profile,
    ocr_sources=original_token_tuple,
    extractor_sources=original_field_tuple,
) as owner:
    threshold = owner.construct_decimal(
        sign=0, coefficient="50", quantum_exponent=-2,
    )
    # Construct genuine ConfidenceRuleV0/configuration records here, using
    # owned threshold/domain values. Then run the existing proposed stages.
    # Keep this scope open through construction and subsequent reuse.
```

`construct_decimal` accepts recipes only. No method adopts an existing Decimal.
`require_owned(value)` performs exact type/identity lookup without formatting,
equality or tuple inspection of an unregistered object.
`confidence(value=..., source_id=...)` converts the captured source's exact
native confidence with the unchanged accepted native-confidence helper.
This boundary accepts only original native int/float/None. Every Decimal input
is rejected, including scope constants, ranking results, converted confidence
from the same source or another source, foreign values and opaque legacy values.
Numeric ownership alone cannot establish source attribution; use
`require_owned()` independently when checking an already-created Decimal.
`None` remains missing; zero is never missing. Source IDs must be unique across supplied token
and field anchors and fit the explicit ID length cap. This restricted lookup
does not prove whole-receipt or candidate membership.

CR01 admission order is source ID exact type, length, charged lookup, captured
inventory membership, exact OCR/extractor record role, unchanged original ID
and captured native-value identity, supported native input type, exact supplied
value identity, then the accepted native helper. That helper independently
checks its original anchor and extractor status before conversion. Changed
source IDs/values reject before conversion. Valid repeated native conversions
remain permitted, preserving the original records and representations.

`divide_ratio(numerator=..., denominator=...)` accepts exact bounded integers
with 0 <= numerator <= denominator and denominator > 0. The scope creates both
Decimal operands from recipes and owns the result at the division site.
`zero` and `one` are scope-created constants. `state`, `work_units`,
`constructions`, `division_calls` and `registry_size` expose local observations,
not authority or a transferable validation certificate.

## Actual producer hooks

Suspicion validates owned configuration values before its existing finite and
domain comparisons, and uses anchored conversion instead of `Decimal(str(x))`
inside the selected route. Minimum/direct aggregation keeps the original
evidence object. Detection also checks configuration ownership when handed a
previously constructed configuration.

Ranking delegates only its existing fraction-to-Decimal boundary. Its audit
refuses an unowned supplied similarity before edit-distance reconstruction.
Candidate values, exact rational ordering, identifiers, tie payloads and
provenance retain their existing meaning.

Feature confidence uses anchored conversion and retains the existing [0,1]
domain. Fixed comparison constants and c0 lexical one come from the scope;
altered lexical agreement reuses the original owned ranking value. Slot
construction verifies ownership before using Decimal leaves. Missing layout
and retailer values and purchase-date arithmetic/price N/A remain unchanged.

Legacy default branches retain their original conversions and behavior. There
is no global Decimal monkeypatch, callback-based scorer or automatic activation.

## Arithmetic and logical resources

Recipe construction preserves sign, coefficient and quantum using the unchanged
ingress helper. Native conversion preserves the existing Decimal(str(native))
representation under the accepted helper's runtime checks.

Ranking uses precision 34 and HALF_EVEN, Emin=-999999, Emax=999999,
capitals=1, clamp=0 and exactly DivisionByZero/InvalidOperation/Overflow traps.
Scope entry and every division inspect the effective legacy Context defaults;
incompatibility rejects instead of mutating global/default/thread contexts.
Ordinary thread-local precision/rounding does not affect this rank operation.

Integer width is checked before formatting or arithmetic. For bit cap B<=64,
integer decimal spelling needs at most ceil(B/3) digits because 2**3 < 10.
A nonzero ratio has adjusted exponent at least -B; precision 34 bounds its
quantum below by -B-33. Output needs at most 34 significant digits. The selected
coefficient/exponent profile must accommodate conservative bounds before
division. Zero ratio has zero quantum. Existing candidate text and DP work
remain outside S01's numeric-operation claim.

Before construction the owner reserves registry entries and charges 1+D units
for a D-digit recipe. Before division it reserves three entries and charges
(2*ceil(B/3)+34)**2 logical units, then charges operand recipes normally.
The recipe helper separately enforces its exact construction/work limits.
Anchored native conversion has its own explicit counters; the owner additionally
charges source-ID lookup length and publication capacity. Every temporary owned
numeric object is retained until closure and counts against registry capacity.
Alias reuse creates no new object but charges an ownership lookup. Remaining
budget checks happen before the next operation; equality is allowed.

These are deterministic logical charges, not measured CPU instructions,
byte-exact memory bounds or whole-graph/cumulative validation reservations.

## Lifetime and errors

A scope belongs to its creating thread/task and cannot be nested or reentered.
Context propagation into another task/thread confers no right to use it. An
internal weak-owner index distinguishes live foreign ownership; each open scope
retains strong references to its numerical objects. Neither identity nor that
index authenticates a producer. Trusted classes/runtime and quiescent external
aliases remain assumptions; no Python lock provides global mutation exclusion.

Any controlled-operation rejection clears all owned numerical/source references
and aborts the scope. A caught failure does not enable fallback: the selection
remains fail-closed until context exit. Closure invalidates numerical ownership,
but does not mutate a graph that still references those immutable values.
Normal legacy use outside a scope is unaffected. New owned invocation requires
new controlled construction; old graph objects cannot be retrospectively owned.

Errors form a distinct RuntimeError family, avoiding legacy ValueError wrapper
misclassification. Codes distinguish invalid profile/type/value, unregistered or
foreign ownership, closed/invalid scope, arithmetic mismatch, representation
limits, work exhaustion, source mismatch and controlled operation failure.
Native/helper work exhaustion maps to the work category, while size, registry
and construction-count exhaustion map to the representation category.
Messages contain only closed codes. Dependency errors are replaced outside their
handler, without upstream diagnostic text/causes/contexts. Process interrupts and
MemoryError raised directly at this layer propagate after cleanup.

## Verification boundary

The new suite uses real shared records and existing validators, not substitute
contracts. It compares supported candidate and V2 serialized bytes, readiness,
rank/feature Decimal tuples, missing/N/A states and original relationships.
The all-ineligible fixture is a graph-level synthetic EXTRACTED invalid original,
not a claim that natural B2 emits that original. Independent native and ratio
tuple oracles supplement differential comparisons.

Test-only explicit profile: coefficient digits 64, exponent magnitude 340,
recipe constructions 4096, recipe work 1000000, registry 4096, owner work
10000000, divisions 1024, ratio bits 64, source ID code points 256. Nested native
profile is explicitly listed in the test helper, including 256 attempts,
1000000 work units and 128 registry/source anchors. Overrides test boundaries.
None of these limits is approved for production.

Run with the pinned project interpreter, -B, PYTHONDONTWRITEBYTECODE=1,
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1, -p no:cacheprovider and -o addopts=.
Complete D3 admission, alias/cycle traversal, replay/capture equivalence, all
derived work/live-allocation metering and D2 remain separately gated.

## Recorded local verification

Pinned CPython 3.13.7 Windows build bcee1c3, Unicode 15.1.0, Decimal 1.70 /
libmpdec 4.0.0 and pytest 9.0.3. Historical focused invocation: 130 passed,
comprising 114 parameterized S01 cases from 39 top-level test functions and
16 accidentally collected imported TestCase methods (4 backend integration,
12 observational composition). Those 16 methods were regression executions,
not newly authored S01 cases. CR01 imports fixture modules rather than exposing
their TestCase classes to collection. The ordinary
complete two-candidate graph has 11 unique reachable owned Decimals; missing
confidence has eight. Mixed and all-ineligible populations are constructed
through genuine records and validators and compare against the legacy route.

Existing targeted regressions: 1218 passed and 308 subtests passed. A broader
synthetic backend run passed 2471 tests and 1620 subtests. The broad selection
uses all existing test_proposed_*.py modules except this new suite and the
historical untracked Slice 01 suite, plus baseline B1/B3, Contract V0, OCR adapter,
B2, L01/coordinator, five Presentation V1 modules and corrected accounting.
No OCR-runner test or real inference executes. These overlapping regression
runs are not additive evidence of distinct tests. No full bounded-validator,
Kotlin or empirical evaluation result is claimed.

## S01-CR01 correction verification

Before correction, genuine active scopes returned the owned constant one for
both an unknown source ID and a real source with different native confidence.
Two dedicated tests failed with DID NOT RAISE before the implementation change.
The Decimal shortcut was removed; no producer-file or helper change was needed.
The outer anchor inventory now retains the captured native object as well as
the original record and role. No arbitrary Decimal is inspected or adopted.

The corrected suite preserves all 114 original S01-specific cases, including
the eight graph differential cases, and adds 28 CR01 cases. Standalone
collection is 142 cases, with no imported TestCase methods. Coverage includes
constants/derived/converted/foreign/opaque Decimals, OCR-to-extractor and reverse
substitution, missing and signed-zero native values, repeated conversion,
post-capture source mutation, ID precedence, safe diagnostics, and aborted/
closed scope behavior. Rejection returns no numeric output and leaves the
selected scope fail-closed. This is a source-conversion correction, not a new
general ownership, confidence-reuse or full-graph validation policy.

Fresh CR01 verification: focused 142 passed (exit 0); targeted existing
regressions 1218 passed and 308 subtests passed (exit 0); broader existing
synthetic backend regressions 2471 passed and 1620 subtests passed (exit 0).
These runs reported no failures, errors, skips or deselections. The targeted
and broader regression selections overlap and must not be added as unique
coverage. Final collect-only confirmed 142 cases and no imported test methods.

## S02-CP01 read-only capacity

`OwnedNumericScopeV1.inspect_capacity_v1()` returns a frozen
`OwnedNumericCapacityV1` snapshot of the live owner. Each
`NumericCapacityV1` contains the limit and used amount. Remaining capacity is
their difference. The copied profile supplies per-value limits and the
snapshot reports the cumulative owner construction count separately. The
owner registry has a capacity; owner construction count has no independent cap.

Call this on the original thread/task of the active scope, between operations,
with no reentrant use. It reads the actual owner state and child public counters
without constructing or inspecting any Decimal, formatting native confidence,
reading source values, charging capacity, or changing lifetime. It refuses an
inactive, foreign or non-open owner or an inconsistent accounting state.
The snapshot contains only profile and counter data and confers no authority.
It goes stale whenever intervening work consumes capacity.

This adapter is source-pinned for review. It uses owner-held profile copies,
the outer ingress public construction, work and registry counters, and the
native helper's public counters and state. The accepted helper SHA-256 values
are listed below. Recheck the derivation after a helper change.

- Bounded ingress: `75546C70A62844184B065C33FB5EDB81F11F8389821BE4243E5C3C70FFF8B0AC`
- Native confidence: `A5E9D3D9AEC2718CB309D17E270F7875C1E4E15C77A604B5A931C37255A03C6B`

In an open native helper between calls, each published non-null result has one
successful recipe retained by its child ingress. Missing confidence publishes
none. The retained text and digit counts each equal the sum of the published
coefficient lengths. Ingress charges one plus that length per recipe. The
native recipe construction/registry count therefore equals native registry
size, and native child recipe work equals native registry size plus retained
text characters. If an exception disrupts construction or publication the
outer owner aborts, so no live snapshot includes a half-published recipe.
Native child caps are inherited from the native registry and work limits.

### Prospective demand for a future replay caller

Let `b` be the owner's ratio bit limit, `d=ceil(b/3)`, and `k1,k2` be
bounded operand decimal digit lengths. A division needs two outer ingress
recipes, `2+k1+k2` outer ingress work, three owner entries, one division,
and `(2d+34)^2+2+k1+k2` owner work. Check the existing ratio domain and
context pins, coefficient limit of at least `max(b,34)` and exponent
magnitude of at least `b+33`. A caller can bound both digit lengths by
`max(1,d)` after exact-type and bit-width checks.

Each confidence attempt needs `1+len(source_id)` owner work and one native
attempt against the actual captured source. Role, source ID, exact native
identity and, for an extractor, original status must still pass S01 checks.
With `a` captured anchors, missing confidence costs `a+4` native work
and no entries or child recipes. A non-null conversion adds one owner entry,
one native entry and one child recipe. For envelope `q`, coefficient length
`k`, and already produced native count `p`, native work is
`a+6+F+5q+2k+4(p+1)`, and child recipe work is `1+k`.
For a float, `q=24`, `F=25`, and at most 17 coefficient digits and
absolute quantum 340 cover the pinned format. For an int of bit width `w`,
`q=max(1,w+1)`, `l=ceil(w/30)`, `s=1+l+floor(l/99)`, and
`F=1+l*s+2l+s+q`. Float scratch limbs are zero. Reserve peak headroom
`5q` text characters, `2*min(native_coefficient_limit,q)` digit cells
and `s` scratch limbs for the current call. Each successful conversion
keeps `k` text and digit cells after transient reservations are released.
Native binary bytes and retained integer bits are charged at anchor capture
and acquire no additional charge in conversion. A caller using representation
upper bounds must also verify that those bounds fit the configured helper
profile, or refuse the proposed plan.

S02 must calculate a bounded call schedule first, including all repeated
lookups, divisions and confidence conversions reached through observed
and reconstructed parents. Increment retained counts in schedule order,
check peak scratch against available headroom, and check all cumulative
charges using bounded integer arithmetic. Take a fresh snapshot after any
ownership lookups used by preflight and immediately before replay. No
intervening operations, reentrant callbacks, task change or alias mutation
may occur between the final check and dispatch. Inspection and comparison
alone leave capacity untouched. Earlier ownership lookups may already have
charged the owner. The future caller must terminate the enclosing owned invocation
after any refusal or replay rejection. A dispatched replay can consume
capacity, and a controlled S01 failure can abort the owner.

The implementation reports capacity and does not accept or enforce a
prospective demand. The subsequent S02 reservation still needs an independently
proved replay schedule and the provenance, comparison and allocation bounds.
## RG02 opt-in fixed-capacity registry

The process may call `configure_owned_numeric_registry_capacity_v1(K)` before
the first valid `OwnedNumericScopeV1.__enter__()`. Use an exact positive
built-in `int` representable as a platform sequence length. There is no default.
The first successful configuration permanently selects **BOUNDED** mode.
A valid entry that reaches an unconfigured process selects **LEGACY** for the
rest of the process, even after all owners exit. Constructing an owner and
rejecting an invalid entry do not select a mode. Tests of configuration use
fresh subprocesses. There is no reset or migration API.

Configuration claims the mode under the registry mutex, allocates the slot
table outside it, and then publishes the complete table under the mutex. While
this allocation is in progress, another configuration or an owner entry
receives `SCOPE_INVALID`. Allocation failure clears the unfinished claim.
Unexpected ordinary allocation errors give `CONTROLLED_OPERATION_FAILED`.
`MemoryError`, `KeyboardInterrupt` and `SystemExit` propagate after removal of
the unfinished claim. Invalid capacity values give `PROFILE_INVALID` before
mode selection. LEGACY retains the weak-dictionary behavior, diagnostics and
cost schedule and is ineligible for prospective bounded graph admission.

### Reservation and ownership

Each BOUNDED owner requests `m = max_registry_entries` slots. The allowance
includes zero and one, every recipe and every nonmissing native result, and
the two operands and result of each ratio division. One publication consumes
one entry. An owner retains every successful Decimal and origin in an `m`-slot
local array through retirement. Divisions check room for all three entries
before producing either operand. A missing native value consumes no entry.
An exception stops the operation and invalidates the owner, so an unsuccessful
publication cannot be retried as another attempt in the same scope.

The registry allocates exactly `K` slots, each with a reservation reference
and an optional Decimal identity key. An unset reservation denotes a free
slot. A slot with an active reservation and unset key is reserved. Storing
the key publishes ownership after the owner retains the exact object locally.
A one-way retired flag immediately makes all of a reservation's remaining
slots nonauthorizing. A retired reservation becomes reclaimable after the
owner drops its local entry array. An interrupted clear leaves its remaining
slots charged until a bounded sweep visits them. The sweep also recognizes a
dead owner from a callback-free weak reference and clears only the slot
still carrying the exact reservation object it observed. Clearing the key
before the reservation prevents exposing a free slot with a previous key.
No weak-reference callback mutates the table.

The owner check accepts an exact local reference. A local miss may consult
the fixed table while the mutex is held and retain the resolved live foreign
owner through classification. The caller holds the queried Decimal and a
live registration retains it in the original owner's local array. A foreign
match is `FOREIGN_SCOPE`. A retired,
released, detached, or unregistered value is `UNREGISTERED_DECIMAL`. Numeric
equality grants no ownership. OCR/extractor anchor, captured native scalar
identity, signed zero, quantum and recipe validation follow the existing paths.
The bounded path never consults the legacy weak dictionary.

An invalid profile or scope refuses before reservation. A demand greater than
`K` refuses immediately with `REGISTRY_CAPACITY_EXCEEDED`. An otherwise
eligible request prepays the registry work before sweeping or checking free
slots. Insufficient local work therefore gives `WORK_BUDGET_EXHAUSTED` before
that scan. The free-count and all-slot reservation share one mutex critical
section. Too few free slots gives `REGISTRY_CAPACITY_EXCEEDED` before native
initialization or zero/one creation. No owner waits for slots to become free.
Other live owners retain their reservations. A failed entering scope is
terminal. A fresh attempt can succeed after the preceding reservation retires.
Local recipe and representation limits retain their existing codes.

Partial reservation rolls back under the mutex. If clearing it is interrupted,
unremoved slots stay retired and unavailable until a bounded sweep clears
them. A publication failure retires the whole owner, including earlier values.
Retirement is charged in advance and attempted at most once by that owner.
The owner drops its strong references and the scope exits even when table
cleanup fails. A later admission can reclaim the exact retired reservation
without trusting object-ID equality. Independent threads and asyncio tasks
may hold simultaneous reservations. Same-thread registry reentry and public
operation reentry on the selected bounded owner refuse. Registry critical
sections perform no explicit user calls, awaits or finalizer dispatch. The
stale sweep drops temporary foreign owner references outside the mutex.

### Logical work and CP01 observation

The registry charges the existing `max_owner_work_units`. A registry work
unit covers one slot visit and its fixed number of exact identity checks,
bounded machine-word key operations, weak-reference reads and slot updates.
Local fixed-array initialization and release count one unit per cell per
pass. Charges are conservative reservations and are never refunded.

| Operation | Prepaid units | Maximum covered work |
| --- | ---: | --- |
| Entry | `6K + 2m` | `2K` sweep visits including exact-lease rechecks, `K` free-count visits, `K` reservation visits, `K` possible rollback visits, `K` retirement visits, and two `m`-cell local storage passes |
| Publication attempt | `K + 1` | Up to `K` global slot visits and one local slot write. Charged before numeric construction or native conversion for that publication |
| Local lookup | `m` | Up to `m` exact identity checks. The existing one-unit S01 charge still applies |
| Foreign lookup | `K` additional | Up to `K` global slot visits. A miss ends the selected owner |
| Retirement | Included at entry | At most one `K`-slot owner scan, clearing at most `m` slots. A subsequent sweep is paid by its own admitting owner |

For `P` prepaid publication attempts, `L` prepaid local lookups and `F`
prepaid foreign lookups, cumulative registry demand after a prepaid entry is
`6K + 2m + (K + 1)P + mL + KF`. `P <= m` because entries are never reused by a
live owner and a publication failure terminates it. Each lookup is charged
before scanning and `F <= 1` per owner. Repeated local checks are limited by
the cumulative owner ledger. Failed operations may consume the reservation
for a reached prefix. Failure can never publish a successful partial result.
Quarantined slots count against `K` and repeated cleanup failures can therefore
cause capacity refusal. No background task or unbounded retry is used.

`inspect_capacity_v1()` preserves the existing fields. Its optional frozen
`bounded_registry` contains `process_capacity`, `reserved_slots` and
`work_reserved` for the selected owner. Registry work is a subset of
`owner_work.used`. The field is `None` in LEGACY mode. The observation neither
reads other owners' available capacity nor reserves later work. A configured
table has fixed storage independent of prior legacy state. These bounds cover
registry logical work and requested storage, with no bound on native allocator
overhead, general garbage collection, lock waiting, scheduling or runtime.
The supported process uses one imported S01 module in its project interpreter.
Reloading or loading duplicate module instances and sharing state across
subinterpreters are outside the supported lifecycle.
WG02 whole-graph admission and actual backend activation remain outside RG02.

## S01-AV01 source-anchor inspection

`OwnedNumericScopeV1.inspect_source_anchor_binding_v1()` takes the mandatory
keyword arguments `ocr_sources`, `extractor_sources`, `max_anchor_count`,
`max_source_id_codepoints`, `max_total_source_id_codepoints` and
`max_work_units`. A successful check returns `None` and describes the source
relationship at that point in time. It returns no source data or execution
credential. Use a separate fresh CP01 observation for numerical capacity.

Call on the selected, exact OPEN BOUNDED owner, on its creating thread and
task, between operations. Each exact tuple must contain the original records
in its original order. A new tuple with those same ordered objects is valid.
The OCR partition precedes the extractor partition. Keeping this order lets a
caller verify the captured sequence, including the B2 source-reference order
when that is the sequence it supplied. The caller separately checks receipt
membership and B2 evidence relationships.

The native child first captures these exact frozen records. S01 then reads
the same records during the same synchronous initialization. Under the
existing trusted-code and quiescent-source contract, the captured extractor
status and native scalar match the child's capture. After the child admits the
anchor population, S01 makes one additional pass over the extractor tuple,
doing one status read and retaining one reference per extractor. It also
retains one reference to the exact native child. The original source-map
layout and numerical charging schedule are preserved. Release clears the
added references. A replacement child, closed child or differing anchor count
refuses. The verifier compares the live status and scalar by identity, and
checks the original identifier and role. Equal-valued scalar replacements
and detached records fail. The consistency argument assumes trusted private
state and stable source aliases during initialization and inspection.

All four limits are explicit positive built-in integers. With `A` supplied
anchors, width limit `W` and total identifier scan limit `T`, the pre-walk
allowance is

```text
C = min(T, 2 * A * min(W, sys.maxsize))
work = 1 + A + C
```

The setup unit covers fixed owner, limit, shape and population checks and
iterator setup. Each anchor unit covers fixed tuple/dictionary access,
record and identifier type checks, ID length checks, and source, role,
status and scalar identity checks. Both compared identifier widths are
debited from `C` before comparison. The caller can supply a tighter `T`
to reduce the conservative work reservation. Empty inventory costs one unit.
Budget and population refusals precede inventory walking. A later refusal
covers only a reached prefix within the original reservation.

The source dictionary is created empty and only receives unique insertions,
OCR first and extractor second. No deletions occur while it is live. The
pinned CPython combined-table items iterator visits the dense entries in
insertion order. Inspection performs at most `A` item reads, with no hash
lookup, sorting, source copies, numerical operations or record validation
calls. It keeps a constant number of temporary references and bounded-width
counters. These logical bounds exclude allocator, scheduling and physical
memory guarantees.

The inspection guard is reset on exit. Closed refusals preserve source
privacy and detach their exception chains. Neither success nor refusal charges
owner or native work, consumes capacity, modifies registry slots, changes
the selected scope or aborts the owner. This inspection grants no authority
to execute WG03 or reuse the observation after intervening changes.

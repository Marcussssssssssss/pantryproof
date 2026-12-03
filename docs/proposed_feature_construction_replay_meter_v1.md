# D3-S02-FC01 purchase-date feature-construction replay meter

Use `FeatureConstructionReplayScopeV1(profile=...)` with the existing keyword-only `construct_purchase_date_features_v0(operand_audit=..., constraint_results=...)` API. The 31 required profile fields are positive built-in integers below `2**31`. Depth, tuple arity, scalar text width and integer bit width are per value. Depth and integer width cannot exceed 32 and 64 respectively. All other fields are cumulative. The fixture allowances in the tests are synthetic.

The scope preserves the original live OP01 scope and S01 owner. It binds to FR01 and V201 when present at selection. Both are required before public construction and direct aggregate replay. A direct candidate-vector replay requires V201 and a local slot operation can run with only OP01 and S01. FR01 and V201 must share the same OP01 ancestry. FC01 does not invoke or require V202. Each operation rechecks the bound dependencies and owner. The scope belongs to its creating thread and asyncio task, rejects nested selection and public reentry, and refuses failed or closed reuse. A reservation checks every requested counter before committing any. Each usage snapshot is detached.

## Actual call graph

Let `n` be the complete retained candidate/V2 result population and `e` the number of eligible candidates. The original operand audit, each original candidate member and each supplied V2 object are revalidated in place. FC01 charges direct dispatches. OP01, FR01, V201 and S01 account for their own nested work. Use the real legacy reconstruction logic for expected slots and vectors.

| Function or dispatch | Caller and operation | Public construction | Direct result revalidation | Reservation |
| --- | --- | ---: | ---: | --- |
| `_validated_candidate_set` | Entry or result validator. One OP01 parent validation, ordered audit and V2 pairing, two uniqueness populations, nested outcome identity census, and comparisons against actual Theta_A and the first profile | 2 | 1 | Parent before dispatch, retained and output capacities before scans, V2 and identity checks before each call |
| `_expected_vectors` | Entry or result validator. Scan all pairs for V2 eligibility, create only eligible vectors | 2 | 1 | Prepay the whole filter scan and output tuple before the loop. Reserve each record and reconstruction before building arguments. |
| Candidate-vector constructor | `_expected_vectors`, including the rebuilt population | `2e` | `e` | One construction and up to fixed-field scratch per record |
| Candidate-vector validator | Both candidate constructors and the result validator's existing stored-vector pass | `3e` | `2e` | Before the validator body, each nested dependency, identity scan, slot replay and both-operand comparison |
| `_slot_values` | Before each vector constructor and again in each vector validator | `5e` | `3e` | Before token/provenance iteration, numeric conversion, each slot and return tuple |
| Slot constructions | Seven fixed slots per `_slot_values` call | `35e` | `21e` | One reservation before the arguments to each constructor |
| Slot validations | Constructor validation and explicit replay of the seven stored slots by every vector validator | `56e` | `35e` | Reserve actual slot fields, references and value admission before existing validation |
| FC01-direct OP01 parent replays | Candidate-set and candidate-vector validators | `2 + 3e` | `1 + 2e` | Per actual parent |
| FC01-direct candidate audit and shared-candidate replays, each | Candidate-vector validator. The shared validator uses OP01's existing reservation helper | `3e` | `2e` | Before the dispatch |
| FC01-direct V201 aggregate replays | Candidate-set and candidate-vector validators | `2n + 3e` | `n + 2e` | Per actual V2 result, including ineligible candidates in every candidate-set pass |
| FR01 inspections / direct saved readiness replays | Entry and result validator; direct saved replay from result validator | 2 / 1 | 1 / 1 | Before each FR01 entry |
| OP01 parent replays including FR01 contributions | Add FR01's own inspection cost `2 + 3n` and direct cost `1 + 2n` at every call | `7 + 3e + 8n` | `4 + 2e + 5n` | The FR01 and OP01 ledgers own the nested charges |
| Result construction / validations | Public entry and existing result validator | 1 / 1 | 0 / 1 | Before the result constructor or its validator body |
| Result comparisons | Result validator compares saved and reconstructed readiness and compares each stored feature vector after source reference checks | 1 readiness / `e` vectors | 1 readiness / `e` vectors | After both actual operands have been walked and before each recursive comparison |

The figures describe complete valid calls. A retained-prefix failure can reach several V2 validators, reference checks and duplicate comparisons and still produce zero vectors. A failure after filtering may have already produced temporary owned numbers, slots or vectors. Each succeeding stage is charged only when reached, and each charge precedes its operation. A refused operation itself receives no dispatch. Prior charges in any ledger are retained and a successful partial result is never returned.

## Resource schedule and oracles

Use `r` for an actual reference count, `w` for the widest relevant reference, `k` for the existing population at a duplicate-ID check, and `W = 1 + S01 coefficient-digit cap + bit_length(S01 quantum cap)`. A profile refusal names the first failing resource within the attempted charge.

| Counter or dimension | Formula and reservation point | Independent oracle and one-short behavior |
| --- | --- | --- |
| Depth, tuple arity, scalar text width and integer width | Root at depth 1. Refuse before descent past the depth cap, or before reading a wider group, string or admitted integer. | Nested plain tuple and wide-text inputs refuse before comparison. Exact and one-over limits allow the scan. |
| Occurrences and text characters | Reserve one occurrence, `4 + depth` work and one stack slot before examining each exact admitted node. Each string costs its code points, `1 + 3×width` work and `width` text scratch. Count aliases at every occurrence. | Two size-one tuples holding a three-character leaf yield four occurrences and six text characters. One-short prevents equality. |
| Reference items and pairs | Reserve `r` even when references repeat. Reserve `r(r−1)/2` comparisons at `1+w`, `r+8` further work and `8+3r` scratch before insertion-order linear deduplication. Use the same selected pass for uniqueness. | A four-reference literal with repeats reserves six pairs. Five does not dispatch deduplication. |
| Candidate, c0 and aggregate identities | One identity unit immediately before each actual check. Native confidence anchor census pays for the complete existing source population before scanning it. | Identity sentinel sees no dispatch with exhausted capacity. Detaching a source anchor with the same scalar object fails before S01 conversion. |
| Retained items and filtering | Charge the actual `n` retained population before pairing and `n` before each eligible filter, regardless of `e`. Prepay the result tuple and loop scratch. | A two-pair graph requires two filter items before the first filter dispatch. A two-result V2 oracle observes exactly the allowed validations. |
| Duplicate candidate/result IDs | At each reached check, compare with at most `k` prior keys, charge `k(1+width)+1` work. Both ID populations are independent. | Per complete pass, `n(n−1)` total pairs. A late duplicate is rejected after two genuine V2 validations. Exhausted budget prevents membership. |
| Numeric conversions and Decimal work | Before each present confidence, reserve one conversion and `2W²` work and scratch for the domain comparisons. For `m` present OCR values with no missing source confidence, reserve `max(0,m−1)W²` before the minimum. | For 64 coefficient digits and a quantum cap of 340, `W=74`. One below `2W²` never reaches the native producer. Signed zero retains the exact Decimal tuple. |
| Slot groups, records and sequence allocation | Before source gathering, reserve one slot group, `35` fixed scratch and `70` fixed work, plus tuple reservations of `6t`, `4(p+3)` and `4(s+2)` for bound tokens, provenance members and target source IDs. Add one record with eight scratch/work units before each constructor. | A genuine slot group makes seven constructor calls. A six-record budget prevents the seventh, and an exhausted slot-group budget prevents the first. |
| Vector and aggregate construction | One vector and 16 work/scratch before argument work. Also record one reconstruction in the result's expected pass. Reserve one result and 16 work/scratch before its constructor. | Exhausted vector, reconstruction and result budgets leave their protected dispatch sentinels untouched. |
| Slot, vector and result validations | Charge their own direct count before the body. Exact nested scans reserve tuple capacity or use the slot layout walk. A slot text scan is paid before `strip` and uniqueness. Upstream traversals are separate. | The genuine public and direct count formulas above provide independent validation-count oracles. |
| Upstream replay | Charge one fixed FC01 dispatch before each named parent, candidate audit, shared candidate, readiness, or V2 call. | Sentinels cover the actual parent, readiness inspector, saved readiness validator and V2 result. FR01 and V201 refusals abort the FC01 caller. |
| Comparison, temporary storage and total work | A tuple or record weighs `1+arity+child weights`. An exact string or enum value weighs `1+length`. An owned Decimal weighs `1+W` plus the Decimal comparison allowance. Reserve twice the sum of both actual operands before structural equality, and `W²` for each Decimal occurrence for comparison work/scratch. When exact Decimal representation is compared, reserve `16W` work and `8W` scratch before the two tuple inspections. | Two size-one tuples with one three-character leaf apiece require 24 comparison units, 58 temporary slots and 68 work units in the local oracle. One-short triggers before equality. Distinct equal slots pass when their exact Decimal representations match. |

## Numerical continuity

The selected conversion accepts exact built-in integers and finite floats. FC01 checks the actual OCR token or field against its S01 anchor before invoking the existing source-native producer. S01 retains responsibility for native scalar identity, text formatting, parsing, recipe construction, coverage of its internal work and exact ownership registration. Feature construction adds no Decimal arithmetic, calls the same built-in minimum, reuses the existing owned one for c0 and keeps the exact ranked similarity for an altered candidate. Finite comparison does not round to an ambient precision. The comparison allowance uses the owned coefficient and quantum limits, including coefficient alignment within the admitted size when adjusted exponents coincide. FR01 retains the raw fingerprints independently. [CPython bundled Decimal comparison](https://github.com/python/cpython/blob/v3.13.7/Modules/_decimal/libmpdec/mpdecimal.c)

Selected revalidation rejects changed exact value types and equal-valued Decimals with different representations. This check uses the owned Decimal's sign, coefficient and exponent. The unselected route keeps its original value-equality behavior. Exact object identities remain controlling where the legacy result stores a source reference, while distinct value-equal Theta_A configurations remain compatible under the existing complete equality checks.

## Remaining scope

FC01 bounds the logical work and logical allocation demand of the named feature construction and replay boundary, assuming trusted project code, stable frozen records during execution and the pinned runtime. It does not supply a native memory, GC or elapsed-time bound, authenticate V2 construction history, or admit a whole D3-S02 graph. No feature policy or V2 eligibility rule changes.

A later aggregate design needs to identify the exact entry point and data populations, bound the sum and order of all reached ledgers for successful and malformed prefixes, and obtain a fresh CP01 capacity snapshot before reservation and admission. The aggregate must include actual S01 construction and replay demands for the complete selected invocation and count V201 or V202 only on paths that dispatch those components. FC01 itself neither issues nor consumes such an admission.

## Reproduction commands

The commands below use the project interpreter with bytecode, cache, plugin autoload and parity evidence output disabled. The baseline and final legacy checks use the same feature-construction command. Each listed line after the function is a separate pytest invocation.

```powershell
function Invoke-FcPytest {
    $env:PYTHONDONTWRITEBYTECODE='1'; $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'; $env:PYTEST_ADDOPTS=''; Remove-Item Env:PANTRYPROOF_M3E_PARITY_EVIDENCE_DIR -ErrorAction SilentlyContinue; & 'D:\Heng\FYP2\pantryproof\.venv\Scripts\python.exe' -B -m pytest -p no:cacheprovider -o 'addopts=' -q --tb=short @args
}
Invoke-FcPytest tests/test_proposed_feature_construction_replay_meter_v1.py
Invoke-FcPytest tests/test_proposed_feature_construction.py
Invoke-FcPytest tests/test_proposed_feature_readiness_replay_meter_v1.py
Invoke-FcPytest tests/test_proposed_feature_readiness.py
Invoke-FcPytest tests/test_proposed_hard_constraint_operand_replay_meter_v1.py
Invoke-FcPytest tests/test_proposed_hard_constraint_context_replay_meter_v1.py
Invoke-FcPytest tests/test_proposed_finalization_replay_meter_v1.py
Invoke-FcPytest tests/test_proposed_limiting_replay_meter_v1.py
Invoke-FcPytest tests/test_proposed_ranking_replay_meter_v1.py
Invoke-FcPytest tests/test_proposed_provenance_replay_meter_v1.py
Invoke-FcPytest tests/test_proposed_identity_replay_meter_v1.py
Invoke-FcPytest tests/test_proposed_owned_numeric_producer_v1.py
Invoke-FcPytest tests/test_proposed_hard_constraint_v2_replay_meter_v1.py
Invoke-FcPytest tests/test_proposed_hard_constraint_v2_serialization_meter_v1.py
Invoke-FcPytest tests/test_proposed_feature_construction.py tests/test_proposed_feature_readiness.py tests/test_proposed_hard_constraint_context.py tests/test_proposed_hard_constraint_operands.py tests/test_proposed_hard_constraint_contracts_v2.py tests/test_proposed_purchase_date_constraint_stage.py tests/test_proposed_purchase_date_calendar_validity.py tests/test_proposed_backend_observational_path.py tests/test_proposed_backend_integration.py tests/test_proposed_candidate_finalization.py tests/test_proposed_candidate_limiting.py tests/test_proposed_candidate_provenance.py tests/test_proposed_candidate_ranking.py
$suite=@(Get-ChildItem -LiteralPath tests -Filter 'test_proposed_*.py' -File | Where-Object { $_.Name -notin @('test_proposed_d3_v0_validation_preflight_v0.py','test_proposed_feature_construction_replay_meter_v1.py','test_proposed_feature_readiness_replay_meter_v1.py','test_proposed_hard_constraint_operand_replay_meter_v1.py','test_proposed_hard_constraint_context_replay_meter_v1.py','test_proposed_finalization_replay_meter_v1.py','test_proposed_limiting_replay_meter_v1.py','test_proposed_ranking_replay_meter_v1.py','test_proposed_provenance_replay_meter_v1.py','test_proposed_identity_replay_meter_v1.py','test_proposed_owned_numeric_producer_v1.py','test_proposed_hard_constraint_v2_replay_meter_v1.py','test_proposed_hard_constraint_v2_serialization_meter_v1.py') } | Sort-Object Name | ForEach-Object { 'tests/'+$_.Name })
$suite+=@('tests/test_baseline_b1.py','tests/test_baseline_b3.py','tests/test_contracts.py','tests/test_layout_b2.py','tests/test_ocr_adapter.py','tests/test_backend_receipt_execution_v0.py','tests/test_backend_synthetic_coordinator_v0.py','tests/test_presentation_v1_conformance.py','tests/test_presentation_v1_projection.py','tests/test_presentation_v1_b2_synthetic_projection_v0.py','tests/test_presentation_v1_synthetic_failure_projection_v0.py','tests/test_presentation_v1_retained_b2_projection_v0.py','tests/test_evaluation_metric_accounting_v0.py')
Invoke-FcPytest @suite
```

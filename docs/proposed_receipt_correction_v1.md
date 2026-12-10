# Receipt correction and scoring integration

## Entry point

Call `pipeline.proposed.receipt_correction_v1.correct_receipt_v1` with the
`B2ExtractionResult` produced by the shared OCR and layout pipeline. If working
from a stored `ReceiptSourceEvidence`, call `extract_b2` first. Both paths consume
the existing source-gate record. A recorded fallback returns its exact disposition,
with no structured preview or field records. Processing exceptions propagate to
the caller for pre-resolution failure recording.

```python
from pipeline.proposed.receipt_correction_v1 import correct_receipt_v1

result = correct_receipt_v1(b2_result, resources=approved_resources, region=region)
rows = result.scoring_inputs()
```

The default call needs only `b2_result`. `ReceiptMethodConfig` controls the
non-date raw-confidence floor and candidate/proposal caps. The existing
purchase-date graph keeps its own versioned development profile and requires
its pinned Windows CPython runtime. Its synthetic diagnostic scorer is disabled
in the receipt path. A uniquely associated split date label can corroborate c0
while preserving the original date trace.

## Candidate and field records

- `result.baseline` and `result.b3` retain the shared B2 result and the output
  of the unchanged B3 rules. B1 continues through its existing entry point.
- `result.fields` contains store, purchase date, each detected item's
  description/quantity/unit price/line total, and receipt total, in that order.
  The original `StructuredField`, `field_id` and `item_row_id` remain available.
  The first candidate is always the exact B2 c0. An existing missing or unresolved
  field has a null c0 value. The method creates no fields for undetected rows.
- Upstream suspicion uses raw OCR or extractor confidence, required content,
  type validity, role and line conflicts, and receipt arithmetic. Terminology
  and price are downstream evidence. A clean field still gets a c0 audit.
  Equivalent B3 formatting may change the display of c0 without changing its
  value in the candidate record.
- `field.candidates` retains candidate ID, raw and renderable values,
  source kind, exact OCR token IDs and spans, B3 event IDs, resource references,
  normalized key, rank and overflow state. The non-date path reuses the
  shared normalization and edit-similarity primitives. Its preliminary order
  uses source kind, descending edit similarity, smaller OCR source-order
  displacement, and normalized text. Non-date defaults keep four candidates
  including c0 and inspect at most 24 proposals per field.
- `audit_status == SCORING_ELIGIBLE` identifies scorer inputs. Rejected
  candidates carry constraint reasons and applicable arithmetic diagnostics.
  Overflow candidates have a limit record and provenance. Neither group has
  a scoring vector. `replacement_support` on an altered candidate records
  positive non-price evidence and must be present for replacement. A price
  lookup never generates a candidate or satisfies that requirement.
- Explicit numeric observations must be linked to one field role and one
  detected row, or to the receipt footer for the total. Arithmetic uses the
  B3 Decimal grammar and tolerance. Altered numeric values require direct
  source evidence and an exact or currency-rounded match on their primary
  equation. Matched weight units support arithmetic. Incomplete units,
  promotions, adjustments and missing operands retain explicit diagnostics.
  Observed-row sums do not establish receipt completeness.
- `result.preview` and the field recommendations are development outputs.
  They retain c0, recommend a uniquely supported change, or request review.
  Competing sources or inconsistent combined numeric changes retain c0 and
  route to review in this preview. The scoring workflow should consume the candidate
  records and apply its own frozen selection and policy. In particular, a
  development correction can be shown when c0 is invalid or missing. The
  availability of a calibrated c0 replacement comparison must be evaluated
  under Algorithm 4.1 before interpreting any candidate as an automatic
  replacement. The preview makes no commit decision.

### Scoring vector

`result.scoring_inputs()` contains only admitted candidates. Every row carries
receipt, field, row, candidate and c0 IDs, non-price replacement support, and
these seven values in the existing `FEATURE_SLOT_ORDER`.

| Slot | Meaning |
| --- | --- |
| `q_o` | Minimum available native confidence when all candidate-linked OCR tokens provide it. The date graph retains its existing B2-token recipe. |
| `q_e` | Native B2 field confidence when supplied. |
| `a_l` | Normalized edit similarity to c0, with 1 for a non-null c0. |
| `a_y` | Positive source association when established, otherwise missing. The legacy date graph generally leaves it missing. The checked split-date link supplies it. |
| `s_r` | Positive versioned retailer support when an applicable entry supports the reading. |
| `s_a` | B3-equation agreement where the necessary observations are comparable. Missing when arithmetic is unavailable or inapplicable. |
| `s_p` | 1 for `PRICE_SUPPORTED`, 0 for `PRICE_CONFLICT`, and null for unavailable, inconclusive or inapplicable evidence. |

Values are `Decimal | None`. The parallel mask is true for null slots.
Per-candidate slots expose missing reasons and provenance references. There is
no imputation or probability calculation in the receipt path. The score input
record can be serialized with `pipeline.proposed.contracts.to_deterministic_json`.
Cache candidate IDs with receipt and field IDs and keep the source evidence
for any downstream selection. The candidate records describe single-field
substitutions. Recheck combined substitutions if the frozen scorer selects
multiple changes involving the same equation.

## Resource inputs

`ReceiptResources` takes an optional `TerminologySnapshot` and an optional
`MalaysianPriceSnapshot` paired with a `PriceDiscrepancyRule`. Each snapshot
declares an ID, version, date, provenance origin, source and rights references.
Training-derived resources also require a training-manifest reference.
Snapshot contents receive a deterministic SHA-256 reference. The input owner
must substantiate provenance, rights and split membership before use. A
declared source string by itself does not establish eligibility.

- A terminology entry maps an exact OCR field surface to an equivalent
  receipt-field value. Retailer entries are scoped to an exact retailer ID.
  Pantry entries apply to descriptions. Generic pantry categories and
  downstream product-normalized identities are separate from the scored
  receipt description. An optional product key must identify the comparable
  product and pack or measurement unit.
- The Malaysian price lookup requires uniquely resolved retailer and product
  keys, a valid receipt date, an explicit region, MYR-compatible unit price
  evidence, an exact price basis, and one corresponding dated band. It
  compares the observed unit price with the inclusive interval
  `[low * (1 - tolerance), high * (1 + tolerance)]`. When the price evidence
  is applicable, the audit records the band, snapshot reference, rule and
  traceable unit-price tokens. Missing observations are `PRICE_UNAVAILABLE`.
  Ambiguous reference matches, incompatible observed promotion or units, and
  out-of-band observations with unspecified reference promotion are
  `PRICE_INCONCLUSIVE`. Both states stay null.
  Any external discrepancy can support scoring or review only alongside the
  relevant non-price decision conditions.
- To measure price coverage, report applicable item-price evidence over
  detected item rows and include missing-reason counts. A consistent counting
  point is the c0 item-description record per row, with absent features and
  unresolved descriptors counted separately. The runner should freeze its
  exact denominator and any post-selection coverage metric before analysis.

### PriceCatcher development snapshot

`resources/receipt_pricecatcher_kl_v1.json` contains four PriceCatcher outlet
names and two separately documented outlet aliases for AEON. The names cover
Lotus's Cheras, Lotus's Wangsa Walk, AEON Wangsa Maju / Alpha Angle, and AEON
Taman Maluri. The retailer keys are outlet-scoped and retain the chain and
premise code. Exact company or outlet matching requires a listed name. A chain
name alone cannot establish the outlet.

Eight grocery lookup records pair exact Malay terms with eight separate pantry
identities and source categories. Their receipt values preserve the receipt
target. Use `terminology.pantry_matches(resolved_description, retailer_id)` for
independent semantic evidence. Retain unresolved status when the mapping is
absent or ambiguous. A generic PriceCatcher item ID describes a monitored
commodity, with no SKU guarantee. There are zero verified retailer receipt
abbreviation mappings. The official premise/item tables establish nomenclature
and scope. A receipt abbreviation requires an additional eligible source that
actually documents the printed surface and its expansion.

The 16 observed MYR values cover five 1 kg commodities at the four premises
on 1–2 November 2025. The artifact stores each observation as a one-day point
band and requires exact premises, region `W.P. Kuala Lumpur`, item key and
explicit per-kg receipt evidence. Dates, codes, units, applicability, version
and provenance are in the JSON. Source promotion status is unspecified.
Point agreement is compatibility evidence. A discrepancy against a point
without documented promotion applicability stays inconclusive. The source
contains no corroborated package-level or wider geographic coverage for this
snapshot.

The artifact contains an attributed, filtered extract of the Ministry of
Domestic Trade and Department of Statistics Malaysia PriceCatcher tables
(CC BY 4.0). The fixed lookup hashes, source URLs, versioned historical byte
range and source rights are embedded in the artifact. The range contains
complete source records for both selected days. The outlet names were
cross-checked with the retailer pages. Only factual names and aliases from
those pages are stored. Receipt, validation and held-out data did not contribute
to these resources. Before any cohort use, confirm date/outlet applicability
and freeze eligible resources and discrepancy settings prospectively. Filter
out any chain prohibited by the unseen-retailer cohort design.
[Price observations](https://data.gov.my/data-catalogue/pricecatcher)
[Premise lookup](https://data.gov.my/data-catalogue/lookup_premise)
[Item lookup](https://data.gov.my/data-catalogue/lookup_item)
[Lotus's Cheras](https://corp.lotuss.com.my/stores/store-locator/lotuss-cheras)
[Lotus's Wangsa Walk](https://corp.lotuss.com.my/stores/store-locator/lotuss-wangsa-walk)
[AEON locations](https://aeonretail.com.my/our-locations/)
[AEON Taman Maluri](https://aeonmallmy.com/page/mall/aeon-mall-taman-maluri)

## Training and scoring integration

1. Call `load_receipt_resources(path, discrepancy_rule=approved_rule)` from
   `pipeline.proposed.receipt_resources_v1`. Pass `None` for the rule to load
   terminology only. Freeze the actual snapshot references, correction
   configuration and exact region source with the run. Keep retailer/date/basis
   unknown where system-side evidence is missing. No rule or threshold is
   selected by the loader. For the recovered metrics, supported and conflicting
   evidence count as available. Unavailable and inconclusive item evidence
   count as missing, with their original state and reason retained in the audit.
2. Run `run_proposed_receipt_v1(b2_result, resources=resources, region=region)`
   from `pipeline.proposed.receipt_research_v1`. On a processable receipt it
   returns `NOT_READY` with `result.correction` and no policy output. Read
   `result.correction.fields` for the complete ordered audit and call
   `policy_candidate_evidence(result.correction)` for admitted candidates by
   field ID. Its `CandidateEvidence` values use the existing seven slots and
   bind the typed OCR package, candidate provenance, correction configuration
   and resource identities. Add independent labels through the scoring workflow's
   `LabelledCandidate`, fit on permitted training receipts, and calibrate the
   frozen scorer on validation only. Keep alignment development out of fitting.
3. Instantiate `ReceiptVerification(frozen_scorer, frozen_calibration,
   settings_for)`. The last argument returns
   `FieldVerificationSettings(pantry_relevant, policy, replacement_margin,
   unresolved_conflict)` for each `ReceiptFieldEvidence` using the approved
   field-impact and conflict rules. The `policy` is the existing
   `VerificationPolicy`. Supply a frozen configuration for each run scope.
   Predeclare the PT1/PT2 selection grids and freeze the applicable operating
   points from validation under the recovery workstream protocol.
4. Pass a callback to `evaluation.research_runner_v0.run_predictions` that
   applies the corresponding `ReceiptVerification` and returns its
   `SystemOutput`. Save the full correction and verifier audits with the
   frozen scoped predictions and retain the shared OCR evidence by digest.

```python
def proposed(source, b2, scope):
    outcome = run_proposed_receipt_v1(
        b2,
        resources=resources_by_scope[scope.identity_key],
        region=approved_region_for(source),
        correction_config=correction_configs[scope.identity_key],
        verification=verification_by_scope[scope.identity_key],
    )
    if outcome.state is not ResearchMethodState.POLICY_APPLIED:
        raise NotAssessable("The proposed policy is unavailable for this run.")
    save_pre_reference_audit(scope, source.receipt_id, outcome)
    return outcome.output
```

The runner already bypasses the callback on recorded gate insufficiency.
Direct calls return `FALLBACK_NO_UPDATE` with the original disposition in
`result.correction.fallback_disposition`. Eligible alternatives can contribute
training evidence for a field with ineligible c0. Runtime verification retains
that c0 and requires review with unavailable probability. Final projection
uses selected raw receipt values and original row/field identities. Combined
numeric changes undergo a shared arithmetic check. Changed price context
causes affected comparisons to revert to c0 for review. The full audit keeps
the individual verifier decisions and the resulting reversion reasons. The
method performs no inventory write.

## Recovery and release status

Recovery transferred the receipt correction, context and resource modules and
their focused test from the historical correction workspace, plus
`research_runner_v0.py`, `research_policy_v0.py`, `research_metrics_v0.py`,
`test_research_workstream_v0.py` and
`research_evaluation_workstream_v0.md` from the historical evaluation workspace.
The overlapping `purchase_date_correction_v0.py` took the historical optional
diagnostic-scoring switch with its original default. The research caller turns
those scores off. The legacy purchase-date graph retains its admitted Windows
CPython 3.13.7 dependency. The T15-pinned execution evidence refers to its
recorded source bytes and retains its undetermined consumption status.
The changed purchase-date file and this receipt-level path need separate
source identities for any future execution authorization.

Focused verification on Windows CPython 3.13.7 passed 48 tests across the
recovered correction and evaluation tests, the existing purchase-date MVP
tests, and the new receipt-to-policy integration tests. The suite used stored
or synthetic OCR evidence and one public price-reference snapshot.

Empirical readiness still depends on the cleared seven-field cohort, source
and split freeze, alignment and adjudication, applicable resource coverage
and documented abbreviations, training fit, validation calibration, trusted
Theta_A and governed PT1/PT2 settings. The recovered runner supports training and
validation development runs. Held-out execution needs its own approved
freeze and remains unavailable through this runner.

## Android-facing backend

The existing entry point is `python -m scripts.dev_local_image_backend_v0 serve
--manifest <absolute-serve-manifest> --approval-sha256 <reviewed-serve-digest>`.
Select the seven-field path by adding `receipt_method` to the separately
approved serve manifest. The original serve format selects the historical
purchase-date path. The seven-field method consumes the retained B2 result
after the sole live evidence gate. Insufficiency bypasses correction and
retains the existing V1 fallback. A proposed-method exception uses the V1
`PRESENTATION_PROJECTION_FAILURE` envelope, with a private fixed
`PROPOSED_METHOD_FAILURE` code in the evidence. The existing image, runtime,
gate, deadline and single-admission safeguards still apply.

| Member of `receipt_method` | Required value |
| --- | --- |
| `method_id` | `PROPOSED_RECEIPT_V1` |
| `region` | Governed receipt region, or null when unavailable |
| `resource_snapshot` | `FilePin` with absolute local path, length and lowercase SHA-256. The launcher checks the exact bytes it decodes. |
| `price_rule` | Null for terminology only, or the approved `rule_id` and exact decimal string `relative_tolerance` |
| `correction_config` | Frozen `candidate_limit`, `proposal_limit` and exact decimal string `confidence_floor` |
| `verification` | Null for explicit unverified review, or the complete frozen artifact object below |

The scoring workflow can export the `scorer` and `calibration` values as JSON dataclass
records from `FrozenScorer` and `FrozenCalibration`, including their nested
`FitConfiguration`. Scorer weights are a JSON array with the intercept,
seven feature weights and seven missingness weights in the existing order.
Include both canonical properties as `scorer_sha256` and
`calibration_sha256`. The calibration record binds to the same scorer.
`field_settings` contains a `FieldVerificationSettings` record for every
`ReceiptFieldName` value. Each record contains Boolean `pantry_relevant`
and `unresolved_conflict`, numeric `replacement_margin` and a nested
`policy` with `acceptance_threshold` and `force_review`. This is the format
for fixed settings by field role. An approved Python composition can pass an
existing `ReceiptVerification` with its own `settings_for` callback through
`OperationalReceiptMethodV1` if the governed settings depend on more than
field role. A malformed or mismatched artifact blocks startup. The reviewed
serve digest binds resource and policy inputs together. The approver must
confirm those inputs match the approved scoring freeze.

### Presentation and confirmation

With supplied verification, producer `PROPOSED_RECEIPT_V1` emits the final
pre-review selection through V1. `originalAutomaticValue` means the value
emitted by that producer before user edits. `presentationValue` applies
only V1 formatting. B2 c0 stays in the backend audit. Status, absence
reason, token aliases and row aliases retain their V1 meanings.
Calibrated probabilities stay in the audit and `nativeConfidence` is null
for the policy projection. V1's existing strict value grammar continues to
govern which values can be published.

With `verification: null`, producer `PROPOSED_UNVERIFIED_REVIEW_V1` serves
the original B2 draft for the existing user confirmation flow. The evidence
records `NOT_READY`. Candidate generation and its development recommendations
remain visible in the audit. Android's V1 adapter currently discards producer
metadata, so the user sees the editable review draft without a distinct
unverified label. Both modes require the existing explicit Android
confirmation for inventory preview. These operational records remain separate
from formal PT1/PT2 outputs and from user edits or confirmed inventory.

The smallest shared extension for full on-device review is a versioned
optional review block keyed by existing field aliases. The receipt block
needs method readiness and receipt disposition. Each affected field needs B2
c0, selected candidate ID, field disposition and reason, alternatives with
source references, retailer and price evidence state and provenance, and a
nullable calibrated probability. The existing selected value and row/token
aliases can be reused. The Android decoder and review view need owner
coordination to consume the block. V1's closed member sets prevent sending it
today.

### Evidence and execution

The existing single-attempt collector writes
`generated-proposed-research-evidence.json` next to the new serve manifest
after the processor drains. The record includes OCR and gate evidence, B2
c0 fields, candidate eligibility and provenance, feature values and
missingness, configuration and artifact identities, decisions, final
pre-review output or the unverified review draft, and fixed failure codes.
Pantry mapping candidates are stored separately by row and description field.
The record omits bearer credentials, encoded image bytes, raw exception
messages and later inventory actions.

Genuine execution needs new authorization for the exact source and serve
manifest, a newly approved generated Android export with byte and raster
pins, the approved native runtime and gate configuration, and a fresh
one-attempt bearer token. The T15 evidence and undetermined consumption
remain historical. The seven-field path was verified in memory with generated
OCR and test-only policy artifacts through the existing HTTP response validator.


"""Chapter 5 evidence outputs from the existing metric-accounting implementation."""

from collections import Counter, defaultdict
from dataclasses import asdict, is_dataclass
from fractions import Fraction
import json
from csv import DictWriter
from io import StringIO

from evaluation.research_files import digest, pin_bytes, read_json, write_artifact
from evaluation.research_metrics_v0 import (
    FieldCounts, Match, Rate, classify_pt1, compare_with_b3, oracle_residual_interval, summarize,
)
from evaluation.research_runner_v0 import canonical_bytes
from pipeline.contracts import PolicyState, ReceiptFieldName


def _json(value):
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, Rate):
        return {**asdict(value), "value": _json(value.value),
                "state": "NOT_ESTIMABLE" if value.value is None else "AVAILABLE"}
    if isinstance(value, FieldCounts):
        return {**asdict(value), "f1": _json(value.f1)}
    if is_dataclass(value):
        return {field: _json(item) for field, item in vars(value).items()}
    if isinstance(value, dict):
        return {key: _json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json(item) for item in value]
    return value


def _metric_rows(rows, macro):
    result = summarize(tuple(rows), macro_average_available=macro, report_price_opportunities=False)
    result["eligible_receipts"] = len(rows)
    result["successful_corrections"] = result["correction_precision"].numerator
    result["harmful_corrections"] = result["introduced_error_rate"].numerator
    result["automatic_cier_unassessed"] = sum(
        row.disposition is PolicyState.AUTO_RESOLVED and row.critical is None for row in rows)
    result["oracle_cier_unassessed"] = sum(
        row.oracle_complete is True and row.residual_critical is None for row in rows)
    result["automatic_critical_event_counts"] = dict(Counter(event for row in rows for event in row.critical or ()))
    result["oracle_critical_event_counts"] = dict(Counter(
        event for row in rows for event in row.residual_critical or ()))
    automatic = result["automatic_cier"]
    residual = result["oracle_residual_cier"]
    result["metric_states"] = {
        "automatic_cier": ("UNASSESSABLE" if automatic is None else
                           "NOT_ESTIMABLE" if automatic.value is None else "AVAILABLE"),
        "oracle_residual_cier": ("NOT_APPLICABLE" if result["oracle_policy_completion"] is None else
                                 "UNASSESSABLE" if residual is None else
                                 "NOT_ESTIMABLE" if residual.value is None else "AVAILABLE"),
        "macro_f1": "NOT_ESTIMABLE" if result["macro_f1"] is None else "AVAILABLE",
        "calibration": "UNAVAILABLE" if result["ece"] is None else "AVAILABLE",
    }
    return result


def _key(packet):
    return f"{packet.scope.system_id}/{packet.scope.configuration_id}"


def _evidence(packets, frozen):
    payload = json.loads(frozen)
    by_scope = {(m["scope"]["system_id"], m["scope"]["configuration_id"]): {
        output["prediction"]["runtime_receipt_id"]: output for output in m["outputs"]
    } for m in payload["methods"]}
    cases = []
    for packet in packets:
        outputs = by_scope[packet.scope.system_id, packet.scope.configuration_id]
        for row in packet.receipts:
            output = outputs[row.receipt_id]
            counts = Counter()
            examples = []
            for field in row.fields:
                decision = field.decision
                errors = [] if field.match in (Match.CORRECT, Match.NOT_APPLICABLE) else [field.match.value]
                if (decision is not None and decision.prediction is not None and decision.original_value is not None
                        and decision.prediction != decision.original_value):
                    outcome = ("CHANGED_UNASSESSABLE" if field.original_correct is None else
                               "HARMFUL_CHANGE" if field.original_correct and field.match is Match.INCORRECT else
                               "SUCCESSFUL_CHANGE" if not field.original_correct and field.match is Match.CORRECT else
                               "WRONG_TO_WRONG" if not field.original_correct else "CORRECT_TO_CORRECT")
                    errors.append(outcome)
                elif field.match is Match.INCORRECT and field.original_correct is False:
                    errors.append("UNCHANGED_ERROR")
                for code in errors:
                    counts[code] += 1
                    examples.append({"code": code, "role": field.field_name.value, "unit": field.unit_id})
            prediction = output["prediction"]
            if counts or row.disposition in (PolicyState.FAILED, PolicyState.FALLBACK_NO_UPDATE) or row.critical:
                cases.append({"method": _key(packet), "receipt_id": row.receipt_id,
                              "disposition": row.disposition.value,
                              "failure_stage": output["disposition"].get("failure_stage"),
                              "execution_state": prediction["execution_state"],
                              "completeness_issues": output["completeness_issues"],
                              "critical_events": row.critical, "error_counts": dict(counts), "fields": examples})
    return sorted(cases, key=lambda row: (row["method"], row["receipt_id"]))


def _resource_results(observations, rows, macro, minimum, manifest):
    if set(observations) != {row.receipt_id for row in rows}:
        raise ValueError("Price observations must cover the exact frozen comparison population.")
    groups = defaultdict(list)
    counts = Counter()
    reasons = Counter()
    coverage_states = Counter()
    for row in rows:
        evidence = observations[row.receipt_id]
        coverage_states[evidence["status"]] += 1
        statuses = [item["status"] for item in evidence["items"]]
        counts.update(statuses)
        reasons.update(item["reason"] for item in evidence["items"])
        groups["retailer:" + ("EXACT_OUTLET" if evidence["retailer_id"] is not None else "UNRESOLVED")].append(row)
        if evidence["retailer_id"] is not None:
            groups["outlet:" + evidence["retailer_id"]].append(row)
        availability = ("COMPARABLE" if any(s in ("PRICE_SUPPORTED", "PRICE_CONFLICT") for s in statuses) else
                        "INCONCLUSIVE" if "PRICE_INCONCLUSIVE" in statuses else
                        "UNAVAILABLE" if statuses else "NO_EMITTED_ITEM")
        groups["price:" + availability].append(row)
    for cohort in manifest.cohorts:
        if cohort.kind.value != "PRIMARY_TIER_A":
            ids = frozenset(cohort.receipt_ids)
            groups[cohort.kind.value] = [row for row in rows if row.receipt_id in ids]
    groups = {key: {"status": "DESCRIPTIVE" if len(group) >= minimum else "BELOW_DECLARED_MINIMUM",
                    "eligible_receipts": len(group),
                    "metrics": _metric_rows(group, macro) if group else None}
              for key, group in sorted(groups.items())}
    statuses = ("PRICE_SUPPORTED", "PRICE_CONFLICT", "PRICE_UNAVAILABLE", "PRICE_INCONCLUSIVE")
    price_counts = {status: counts[status] for status in statuses}
    return {"opportunity": "one emitted B2 c0 item-description row",
            "price_counts": price_counts, "reasons": dict(reasons),
            "receipt_observation_states": dict(coverage_states),
            "coverage": Rate(counts["PRICE_SUPPORTED"] + counts["PRICE_CONFLICT"], sum(price_counts.values())),
            "subgroups": groups}


def write_report(folder, manifest, packets, partition, study, arm, selection, request):
    macro = study["macro_average_available"]
    if type(macro) is not bool or type(study["bootstrap_seed"]) is not int:
        raise ValueError("Freeze macro empty-role handling and bootstrap seed before reporting.")
    minimum = study["subgroup_minimum_receipts"]
    if type(minimum) is not int or minimum < 1:
        raise ValueError("A prospective descriptive subgroup support rule is required.")
    if not packets or len({packet.prediction_sha256 for packet in packets}) != 1:
        raise ValueError("One paired prediction freeze is required for each result table.")
    methods = {_key(p): p for p in packets}
    b3, = (p for p in packets if p.scope.system_id == "B3")
    point = selection.pt1.pt1
    primary = methods["PROPOSED/" + (point or arm["rq1_configuration_id"])]
    if primary.oracle_enabled and partition == "held_out" and primary.scope.configuration_id != selection.pt2.pt2:
        raise ValueError("Only the approved PT2 policy may receive held-out oracle analysis.")
    paired = compare_with_b3(primary.receipts, b3.receipts, seed=study["bootstrap_seed"])
    contributors = Counter(row.contributor_id for row in primary.receipts)
    cluster = (compare_with_b3(primary.receipts, b3.receipts, seed=study["bootstrap_seed"], cluster_by_contributor=True)
               if any(count > 1 for count in contributors.values()) else None)
    pt1 = (classify_pt1(paired, common_coverage_valid=point is not None)
           if partition == "held_out" and study["source_mode"] == "EMPIRICAL" else None)
    pt2_packet = methods.get("PROPOSED/" + (selection.pt2.pt2 or ""))
    pt2_metrics = _metric_rows(pt2_packet.receipts, macro) if pt2_packet else None
    pt2_status = ("NO_VALID_POINT" if pt2_packet is None else
                  "AVAILABLE" if pt2_metrics["oracle_residual_cier"] is not None
                  and pt2_metrics["oracle_residual_cier"].value is not None else "UNASSESSABLE")
    input_key = "validation" if partition == "validation" else "held_out"
    raw = pin_bytes(request[input_key]["predictions"])
    frozen = json.loads(raw)
    evidence = read_json(request["resource_observations"])
    if (evidence["prediction_sha256"], evidence["configuration_sha256"]) != (
            b3.prediction_sha256, b3.execution_sha256):
        raise ValueError("Price and retailer observations belong to another prediction freeze.")
    resources = _resource_results(evidence["receipts"], primary.receipts, macro, minimum, manifest)
    diagnostics = _evidence(packets, raw)
    metrics = {key: _metric_rows(packet.receipts, macro) for key, packet in methods.items()}
    curves = {key: {
        **{metric: values[metric] for metric in (
            "automatic_cier", "automatic_coverage", "confirmation", "oracle_residual_cier",
            "oracle_policy_completion", "unresolved_or_no_update", "receipt_review", "fallback",
            "pre_resolution_failure")},
        "oracle_residual_interval": oracle_residual_interval(methods[key].receipts, seed=study["bootstrap_seed"])
        if methods[key].oracle_enabled else None,
    } for key, values in metrics.items() if key.startswith("PROPOSED/")}
    identity = {
        "manifest_sha256": frozen["manifest_sha256"], "scope": asdict(primary.scope),
        "execution_sha256": b3.execution_sha256, "prediction_sha256": b3.prediction_sha256,
        "references_sha256": b3.references_sha256, "matcher_sha256": b3.alignment_sha256,
        "comparison_rules_sha256": b3.rules.sha256, "validation_selection_sha256": selection.sha256,
        "resource_observations_sha256": request["resource_observations"]["sha256"],
        "ocr_hashes_sha256": digest(canonical_bytes(frozen["ocr_sha256_by_receipt"])),
        "source_mode": study["source_mode"], "arm": arm["mode"], "stage": partition,
        "baseline_configurations": study["baseline_configurations"],
        "arm_design_reference": arm["design_reference"],
        "statistical_design": {"independent_unit": "receipt transaction", "bootstrap_seed": study["bootstrap_seed"],
                               "contributor_clusters": len(contributors), "macro_average_available": macro},
    }
    report = _json({"setup": identity, "primary_extraction_method": _key(primary), "metrics": metrics,
                    "paired_against_b3": paired, "participant_cluster_sensitivity": cluster, "pt1": pt1,
                    "pt1_policy": point, "pt2_policy": selection.pt2.pt2, "pt2_status": pt2_status,
                    "risk_coverage": curves, "resource_analysis": resources,
                    "error_category_totals": dict(Counter(
                        field["code"] for case in diagnostics for field in case["fields"])),
                    "comparison_packet_sha256": {key: packet.sha256 for key, packet in methods.items()}})
    lines = [f"# Tier A {partition} evidence", "", f"Source: {study['source_mode']}",
             f"Arm: {arm['mode']}", f"Primary extraction configuration: {_key(primary)}", "",
             "| System | Receipts | Micro-F1 | Macro-F1 | Automatic coverage | Automatic CIER |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for key, row in report["metrics"].items():
        def display(value):
            value = value.get("value") if isinstance(value, dict) else value
            return "Unavailable" if value is None else str(value)
        cells = [display(row[name]) for name in ("eligible_receipts", "micro_f1", "macro_f1",
                                                "automatic_coverage", "automatic_cier")]
        lines.append("| " + " | ".join((key, *cells)) + " |")
    lines += ["", f"PT1 validation point: {point or 'NO_VALID_PAIR'}",
              f"PT2 validation point: {selection.pt2.pt2 or 'NO_VALID_POINT'}",
              f"PT2 evidence: {pt2_status}",
              "Use the JSON tables for denominators, intervals, operating points and error evidence."]
    return {
        "results": write_artifact(folder, "results.json", report),
        "results_summary": write_artifact(folder, "results.md", ("\n".join(lines) + "\n").encode()),
        "error_evidence": write_artifact(folder, "error_evidence.json", _json(diagnostics)),
        "comparison_packets": write_artifact(folder, "comparison_packets.json", [asdict(packet) for packet in packets]),
    }


def compare_arms(folder, pins, design_reference):
    if not design_reference or not pins:
        raise ValueError("A prospectively approved arm-comparison design and held-out results are required.")
    records = [read_json(pin) for pin in pins]
    arms = {report["setup"]["arm"]: report for report in records}
    if len(arms) != len(records) or "full" not in arms or len(arms) < 2:
        raise ValueError("Supply the full arm and distinct completed comparison arms.")
    fixed = ("source_mode", "stage", "manifest_sha256", "references_sha256", "matcher_sha256",
             "comparison_rules_sha256", "ocr_hashes_sha256", "baseline_configurations", "statistical_design")
    full = arms["full"]["setup"]
    for item in arms.values():
        setup = item["setup"]
        if (setup["stage"] != "held_out" or any(setup[key] != full[key] for key in fixed)
                or any(setup["scope"][key] != full["scope"][key] for key in ("partition_id", "cohort_id"))):
            raise ValueError("Arm comparison requires paired held-out OCR, references, cohort, rules and baseline.")

    def headline(item, metric):
        value = item["metrics"][item["primary_extraction_method"]][metric]
        return value.get("value") if isinstance(value, dict) else value

    def differences(item):
        result = {}
        for metric in ("micro_f1", "macro_f1", "automatic_cier", "automatic_coverage",
                       "receipt_review", "confirmation", "oracle_residual_cier", "oracle_policy_completion"):
            comparison, baseline = headline(item, metric), headline(arms["full"], metric)
            result[metric] = None if comparison is None or baseline is None else str(Fraction(comparison) - Fraction(baseline))
        return result

    return {"ablation": write_artifact(folder, "ablation_results.json", {
        "design_reference": design_reference, "source_mode": full["source_mode"], "arm_inputs": pins,
        "arms": {key: {"primary_method": item["primary_extraction_method"],
                       "primary_metrics": item["metrics"][item["primary_extraction_method"]],
                       "descriptive_difference_from_full": differences(item) if key != "full" else None,
                       "pt1": item["pt1"], "pt2_policy": item["pt2_policy"], "pt2_status": item["pt2_status"],
                       "risk_coverage": item["risk_coverage"], "resource_analysis": item["resource_analysis"]}
                 for key, item in arms.items()},
    })}


def write_baseline_report(folder, manifest, packets, role, study, raw, release):
    """Render the seven-field ledger without any Proposed dependency."""
    if type(study["macro_average_available"]) is not bool:
        raise ValueError("Approve the macro empty-role convention before reporting.")
    methods = {packet.scope.system_id: packet for packet in packets}
    if len(packets) != 3 or set(methods) != {"B1", "B2", "B3"}:
        raise ValueError("The baseline report requires exactly three system packets.")
    frozen = json.loads(raw)
    by_system = {method["scope"]["system_id"]: method["outputs"] for method in frozen["methods"]}
    dispositions = Counter()
    for output in by_system["B1"]:
        receipt = output["prediction"]["runtime_receipt_id"]
        status = frozen["ocr_status_by_receipt"][receipt]
        gate = output["disposition"]["gate_result"]
        if status == "OCR_COMPLETED":
            status = "COMPLETED_EMPTY" if output["prediction"]["state_detail"] == "OCR_COMPLETED_EMPTY" else "COMPLETED_NONEMPTY"
        elif status == "RECEIVED":
            status = "NOT_RUN" if "ACQUISITION_NOT_RUN" in gate["reasons"] else "UNAVAILABLE"
        dispositions["FAILED" if status == "OCR_FAILED" else status] += 1

    table = []
    metrics = {}
    for system, packet in sorted(methods.items()):
        rows = packet.receipts
        metric = _metric_rows(rows, study["macro_average_available"])
        field_metrics = {}
        for role_field, counts in sorted(metric["field_counts"].items(), key=lambda item: item[0].value):
            fields = [field for receipt in rows for field in receipt.fields if field.field_name is role_field]
            states = Counter(field.match for field in fields)
            available = counts.tp + counts.fn
            emitted = counts.tp + counts.fp + sum(
                f.match is Match.REFERENCE_UNAVAILABLE and f.decision is not None and f.decision.prediction is not None
                for f in fields
            )
            field_metrics[role_field.value] = {
                "reference_support": available, "prediction_count": emitted,
                "tp": counts.tp, "fp": counts.fp, "fn": counts.fn,
                "precision": Rate(counts.tp, counts.tp + counts.fp), "recall": Rate(counts.tp, available),
                "f1": counts.f1, "missing": states[Match.MISSED_REFERENCE],
                "extra": states[Match.UNMATCHED_PREDICTION],
                "unadjudicable": states[Match.REFERENCE_UNAVAILABLE],
            }
        failures = Counter(output["prediction"]["state_detail"] for output in by_system[system]
                           if output["prediction"]["execution_state"] == "EXECUTION_FAILED")
        macro_members = [f["f1"].value for f in field_metrics.values() if f["f1"].value is not None]
        metrics[system] = {**metric, "fields": field_metrics, "failure_counts": dict(failures),
                           "extraction_failure_counts": {code: n for code, n in failures.items() if code != "OCR_FAILED"},
                           "macro_estimable_roles": len(macro_members),
                           "macro_role_f1_sum": sum(macro_members, Fraction(0)),
                           "macro_roles": [role for role, f in field_metrics.items() if f["f1"].value is not None]}
        for field, entry in field_metrics.items():
            table.append({"partition": role.value, "system": system, "field": field,
                          **{key: val for key, val in entry.items() if not isinstance(val, Rate)},
                          **{f"{key}_{part}": _json(getattr(entry[key], part))
                             for key in ("precision", "recall", "f1")
                             for part in ("numerator", "denominator", "value")}})

    seed = study["bootstrap_seed"]
    minimum = study["subgroup_minimum_receipts"]
    paired = {}
    if seed is not None:
        if type(seed) is not int:
            raise ValueError("Approve an integer bootstrap seed.")
        contributors = Counter(row.contributor_id for row in methods["B3"].receipts if row.contributor_id)
        for system in ("B1", "B2"):
            left, right = methods[system].receipts, methods["B3"].receipts
            paired[system] = {"against": "B3", "transaction": compare_with_b3(left, right, seed=seed),
                              "contributor_cluster": compare_with_b3(left, right, seed=seed, cluster_by_contributor=True)
                              if any(n > 1 for n in contributors.values()) else None}
    subgroups = {}
    if minimum is not None:
        if type(minimum) is not int or minimum < 1:
            raise ValueError("Approve a positive subgroup support minimum.")
        for cohort in manifest.cohorts:
            if cohort.cohort_id == methods["B3"].scope.cohort_id:
                continue
            members = set(cohort.receipt_ids)
            slices = {system: tuple(r for r in packet.receipts if r.receipt_id in members)
                      for system, packet in methods.items()}
            support = len(slices["B3"])
            if support:
                subgroups[cohort.cohort_id] = {
                    "support": support, "state": "AVAILABLE" if support >= minimum else "BELOW_MINIMUM",
                    "methods": {system: _metric_rows(rows, study["macro_average_available"])
                                for system, rows in slices.items()} if support >= minimum else {},
                }

    report = _json({"partition": role.value, "source_mode": study["source_mode"], "identity": release,
                    "ocr_dispositions": dict(dispositions), "metrics": metrics,
                    "paired_against_b3": paired, "subgroups": subgroups,
                    "optional_reporting": {"uncertainty": "AVAILABLE" if seed is not None else "NOT_APPROVED",
                                           "subgroups": "AVAILABLE" if minimum is not None else "NOT_APPROVED"}})
    stream = StringIO(newline="")
    csv_writer = DictWriter(stream, fieldnames=tuple(table[0]))
    csv_writer.writeheader()
    csv_writer.writerows(table)

    def display(value):
        value = value.get("value") if isinstance(value, dict) else value
        return "Unavailable" if value is None else str(value)

    lines = [f"# Tier A baseline results, {role.value}", "", f"Source mode {study['source_mode']}", "",
             "| Method | Eligible | Micro-F1 | Macro-F1 | Receipt exact match | Automatic coverage | Automatic CIER |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for system, entry in report["metrics"].items():
        cells = [display(entry[key]) for key in ("eligible_receipts", "micro_f1", "macro_f1",
                 "receipt_exact_match", "automatic_coverage", "automatic_cier")]
        lines.append("| " + " | ".join((system, *cells)) + " |")
    lines.extend(["", "| Method | Field | Support | TP | FP | FN | Precision | Recall | F1 |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
    for system, entry in report["metrics"].items():
        for field, row in entry["fields"].items():
            vals = [display(row[k]) for k in ("reference_support", "tp", "fp", "fn", "precision", "recall", "f1")]
            lines.append("| " + " | ".join((system, field, *vals)) + " |")
    return {
        "results": write_artifact(folder, "results.json", report),
        "results_csv": write_artifact(folder, "results.csv", stream.getvalue().encode("utf-8")),
        "chapter_5_tables": write_artifact(folder, "results.md", ("\n".join(lines) + "\n").encode("utf-8")),
        "error_evidence": write_artifact(folder, "error_evidence.json", _json(_evidence(packets, raw))),
        "comparison_packets": write_artifact(folder, "comparison_packets.json", [asdict(packet) for packet in packets]),
    }

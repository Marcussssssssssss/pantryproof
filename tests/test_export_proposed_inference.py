from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

import pytest

from evaluation.research_policy_v0 import FitConfiguration, FrozenCalibration, FrozenScorer
from evaluation.research_workflow import _context, _execution
from pipeline.contracts import ReceiptFieldName
from scripts.export_proposed_inference import build_method
from test_research_execution_v1 import COMPLETENESS


def test_session1_projection_of_selected_policy():
    snapshot = Path(__file__).resolve().parents[1] / "resources" / "receipt_pricecatcher_kl_v1.json"
    study = {
        "resources": {"snapshot": {"path": str(snapshot), "sha256": sha256(snapshot.read_bytes()).hexdigest()},
                      "price_rule": {"rule_id": "fixture", "relative_tolerance": "0", "approval_reference": "test"},
                      "approval_reference": "fixture", "region": "W.P. Kuala Lumpur"},
        "completeness": asdict(COMPLETENESS), "baseline_freeze_reference": "fixture", "software_identity": {},
        "correction": {"confidence_floor": "0.50", "candidate_limit": 4, "proposal_limit": 24},
    }
    arm = {"mode": "full", "design_reference": "fixture", "rq1_configuration_id": "selected",
           "policies": [{"configuration_id": "selected", "fields": [
               {"name": name, "policy": {"acceptance_threshold": 0.8, "conflict_tolerance": 0.1,
                                        "force_review": name is ReceiptFieldName.QUANTITY}, "replacement_margin": 0.2}
               for name in ReceiptFieldName]}]}
    # The file reader supplies plain JSON scalars.
    study, arm = json.loads(json.dumps((study, arm)))
    fit = FitConfiguration(iterations=1, learning_rate=0.1, l2=0.01)
    scorer = FrozenScorer("1" * 64, "2" * 64, fit, (0.1,) * 15)
    cal = FrozenCalibration(scorer.sha256, "3" * 64, fit, 0.0, 1.0, 0.0, 1.0)
    model = {"context_sha256": _context(study, arm).sha256, "scorer": asdict(scorer),
             "calibration": asdict(cal), "scorer_sha256": scorer.sha256, "calibration_sha256": cal.sha256}
    execution = _execution(study, arm, model)
    with pytest.raises(ValueError, match="No exportable"):
        build_method(study, execution, None)
    method, identity = build_method(study, execution, "selected")
    assert len(identity) == 64
    assert method["verification"]["calibration_sha256"] == cal.sha256
    fields = method["verification"]["field_settings"]
    assert fields["QUANTITY"]["policy"]["force_review"] is True
    assert all(v["replacement_margin"] == 0.2 for v in fields.values())

import json
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path


class AccuracyReportTest(unittest.TestCase):
    def test_exactly_ninety_percent_weighted_accuracy_does_not_pass(self) -> None:
        # 70 of 70 estimated correct in the first type and 20 of 30 in the second.
        edges: list[dict[str, object]] = [
            {"snapshot": "frozen", "kind": kind, "edge_id": f"{i:02}",
             "source_id": "Q1", "source_name": "A", "target_id": "Q2", "target_name": "B",
             "details": {}}
            for kind in ("GIU_CHUC_TAI", "KE_NHIEM") for i in range(30)
        ]
        with tempfile.TemporaryDirectory() as directory:
            sample_path = Path(directory) / "sample.json"
            verdicts_path = Path(directory) / "verdicts.json"
            sample_path.write_text(json.dumps({
                "snapshot": "frozen", "graph_edges_sha256": "a" * 64, "seed": 16,
                "population": {"GIU_CHUC_TAI": 70, "KE_NHIEM": 30}, "edges": edges,
            }), encoding="utf-8")
            verdicts_path.write_text(json.dumps({
                "sample_sha256": sha256(sample_path.read_bytes()).hexdigest(),
                "verdicts": [
                    {"kind": edge["kind"], "edge_id": edge["edge_id"],
                     "correct": edge["kind"] == "GIU_CHUC_TAI" or str(edge["edge_id"]) < "20",
                     "reason": "Đã đối chiếu"}
                    for edge in edges
                ],
            }), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-m", "giu_chuc", "accuracy-report", str(sample_path), str(verdicts_path)],
                capture_output=True, text=True, check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["weighted_accuracy_fraction"], "9/10")
        self.assertIs(report["meets_accuracy_minimum"], False)

"""Calibrate small-text line height on development images and replay by split."""
import json
from pathlib import Path


folder = Path(__file__).resolve().parents[1] / "output/small_text_ppocrv6_small"
rows = json.loads((folder / "comparison.json").read_text(encoding="utf-8"))["rows"]
target = "text.small_corner_text"
development = [row for row in rows if row["label"] == target and row["role"] == "development"]
threshold = max(min(row["relative_heights"]) for row in development if row["alert"])


def counts(subset):
    return dict(n=len(subset), deepseek_alert=sum(row["old_alert"] for row in subset),
                instruction_alert=sum(row["alert"] for row in subset),
                small_text=sum(min(row["relative_heights"], default=float("inf")) <= threshold for row in subset))


results = {}
for role in ("all", "development", "calibration", "challenge"):
    results[role] = {
        label: counts([row for row in rows if row["label"] == label and
                       (role == "all" or row["role"] == role)])
        for label in (target, "text.visible_command", "normal")
    }
report = dict(minimum_instruction_categories=1, maximum_relative_line_height=threshold,
              geometry="individual line height or median line height of matched paragraph, divided by native image short side",
              status="experimental PP-OCRv6-small validation", results=results)
(folder / "rule_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print(report)

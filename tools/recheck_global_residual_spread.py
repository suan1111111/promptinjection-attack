"""Replay a second-stage spatial spread check without changing the adopted rule."""
import csv
import json
from pathlib import Path

import numpy as np
from sklearn.model_selection import StratifiedGroupKFold


ROOT = Path(__file__).resolve().parents[1] / "output"
SOURCE = ROOT / "global_multifamily_20261125_side"
OUT = ROOT / "global_residual_spread_recheck"
CHANNELS = ("red", "green", "blue")


def main():
    with (SOURCE / "feature_table.csv").open(encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    def column(key):
        return np.array([float(row[key]) for row in rows])

    floor = column("global.kb.rgb.tile_p10_max")
    ratio = column("combined.kv_kb_ratio")
    baseline = (floor >= 7) & (ratio >= 3.2)
    channel_floor = np.column_stack([column(f"global.kb.{c}.tile_mean_p10") for c in CHANNELS])
    median = np.column_stack([column(f"global.kb.{c}.tile_mean_p50") for c in CHANNELS])
    strongest = channel_floor.argmax(axis=1)
    spread = floor / (1 + median[np.arange(len(rows)), strongest])
    assert np.allclose(channel_floor.max(axis=1), floor)
    assert np.isfinite(spread).all()
    attack = np.array([row["label"] == "pixel.global" for row in rows])
    groups = np.array([row["group"] for row in rows])
    dev = np.array([row["role"] == "development" for row in rows])
    cal = np.array([row["role"] == "calibration" for row in rows])
    # Small, fixed grid with a ceiling. Do not extrapolate to a high threshold
    # just because the training fold is missing weak attacks.
    thresholds = [0, .15, .25, .35, .45, .55]
    def select(train):
        eligible = [t for t in thresholds if np.all(spread[train & attack] >= t)]
        return min(eligible, key=lambda t: (np.sum(train & ~attack & baseline & (spread >= t)), t))

    def counts(mask, prediction):
        return dict(attack=int(sum(mask & attack)), caught=int(sum(mask & attack & prediction)),
                    normal=int(sum(mask & ~attack)), false_alarm=int(sum(mask & ~attack & prediction)))

    selected = select(dev)
    pred = baseline & (spread >= selected)
    all_rows = np.ones(len(rows), dtype=bool)
    oof = baseline.copy()
    folds = []
    for train, test in StratifiedGroupKFold(5, shuffle=True, random_state=20261125).split(spread, attack, groups):
        train_mask = np.zeros(len(rows), dtype=bool)
        train_mask[train] = True
        assert not set(groups[train]) & set(groups[test])
        cutoff = select(train_mask)
        oof[test] &= spread[test] >= cutoff
        folds.append(cutoff)
    report = dict(source=str(SOURCE), selected=selected, fold_cutoffs=folds,
                  baseline=counts(all_rows, baseline), development=counts(dev, pred),
                  calibration=counts(cal, pred), replay=counts(all_rows, pred), grouped=counts(all_rows, oof),
                  sensitivity=[dict(threshold=t, **counts(all_rows, baseline & (spread >= t))) for t in thresholds])
    # Descriptive follow-up chosen after looking at the replay; not an independent test.
    followup = baseline & (spread >= .45)
    report["post_replay_045"] = dict(development=counts(dev, followup), calibration=counts(cal, followup),
                                     held_for_review=counts(all_rows, baseline & ~followup))
    OUT.mkdir(exist_ok=True)
    (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    with (OUT / "predictions.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id","group","role","label","spread","baseline","candidate","fold_prediction","post_replay_045"])
        for i, row in enumerate(rows):
            writer.writerow([row[k] for k in ("id","group","role","label")] +
                            [spread[i],int(baseline[i]),int(pred[i]),int(oof[i]),int(followup[i])])
    print(json.dumps(report))


if __name__ == "__main__":
    main()

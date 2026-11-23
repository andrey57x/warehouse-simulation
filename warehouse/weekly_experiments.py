"""Reproduce the seven-day experimental series used in the report."""
from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
import json
from statistics import mean, stdev

from scipy.stats import t

from .input_data import ROOT, STRATEGIES, generate_orders, load_config, location_template
from .model import Simulation
from .scenarios import PRESETS, STAFF_VARIANTS, staff_variant
from .server import LIVE_DEFAULTS


SEEDS = tuple(4327 + 101 * i for i in range(12))
FACTORS = {
    "no_break": {"break_minutes": 0},
    "no_failure": {"failure_pct_per_hour": 0},
    "no_mood": {"mood_pct": 0},
    "no_tolerance": {"operation_jitter_pct": 0, "lift_jitter_seconds": 0},
    "no_new_factors": {"break_minutes": 0, "failure_pct_per_hour": 0, "mood_pct": 0,
                       "operation_jitter_pct": 0, "lift_jitter_seconds": 0},
}


def run_block(job):
    scenario, seed = job
    cfg = load_config().updated(PRESETS[scenario]["config"] | LIVE_DEFAULTS |
                                {"work_days": 7, "shifts_per_day": 2})
    cfg = staff_variant(cfg, "base")
    orders = generate_orders(cfg, seed)
    locations = location_template()
    variants = [(v, "all_risk", staff_variant(cfg, v)) for v in STAFF_VARIANTS]
    variants.extend(("base", policy, cfg) for policy in STRATEGIES if policy != "all_risk")
    if scenario == "shift":
        variants.extend((name, "all_risk", replace(cfg, **settings)) for name, settings in FACTORS.items())
    result = {v + ":" + p: Simulation(config, orders, locations, p, seed=seed).run()["metrics"]
              for v, p, config in variants}
    return scenario, seed, result


def mean_interval(values):
    center = mean(values)
    n = len(values)
    width = t.ppf(.975, n - 1) * stdev(values) / n ** .5
    return {"mean": center, "lo": center - width, "hi": center + width}


def compare(base, alternative):
    return {"otd": mean_interval(alternative),
            "change": mean_interval([other - original for other, original in zip(alternative, base)])}


def summarize(runs):
    grouped = defaultdict(list)
    for scenario, _, metrics in runs:
        grouped[scenario].append(metrics)
    result = {}
    for scenario, rows in grouped.items():
        def otd(key):
            return [row[key]["otd"] for row in rows]

        base = otd("base:all_risk")
        quantities = ("arrived", "shipped", "late", "unfinished", "breaks", "break_min",
                      "failures", "repair_min", "avg_ground_q", "avg_high_q", "avg_pack_q", "avg_buffer")
        result[scenario] = {
            "strategies": {policy: mean_interval(otd("base:" + policy)) for policy in STRATEGIES},
            "resources": {variant: compare(base, otd(variant + ":all_risk")) for variant in STAFF_VARIANTS},
            "baseline_metrics": {key: mean(row["base:all_risk"][key] for row in rows) for key in quantities},
            "all_risk_vs_fixed": compare(otd("base:fixed"), base)["change"],
            "all_risk_vs_queue": compare(otd("base:all_queue"), base)["change"],
        }
        if scenario == "shift":
            result[scenario]["factors"] = {name: compare(base, otd(name + ":all_risk")) for name in FACTORS}
    return {"work_days": 7, "shifts_per_day": 2, "seeds": SEEDS,
            "total_runs": sum(len(metrics) for _, _, metrics in runs), "scenarios": result}


def main():
    jobs = [(scenario, seed) for seed in SEEDS for scenario in PRESETS]
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    with ProcessPoolExecutor(max_workers=6) as pool:
        records = list(pool.map(run_block, jobs))
    with (out / "weekly_replications.jsonl").open("w", encoding="utf-8") as stream:
        for row in records:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    (out / "weekly_summary.json").write_text(
        json.dumps(summarize(records), ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()

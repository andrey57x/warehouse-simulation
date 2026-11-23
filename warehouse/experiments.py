from __future__ import annotations

import argparse
import csv
import json
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path
from statistics import mean, stdev

from scipy.stats import t as student

from .input_data import ROOT, STRATEGIES, generate_orders, load_config, location_template
from .model import Simulation
from .scenarios import PRESETS, STAFF_VARIANTS, staff_variant


RESULTS = ROOT / "results"
METRICS = ("otd", "shipped", "late", "unfinished", "mean_lead", "p90_lead", "util_pick",
           "util_lifts", "util_pack", "avg_ground_q", "avg_high_q", "avg_pack_q", "switches",
           "transfer_min", "missed_intake", "missed_pick", "missed_pack")


def interval(values: list[float]) -> dict:
    center = mean(values)
    half = float(student.ppf(.975, len(values) - 1)) * stdev(values) / len(values) ** .5
    return {"mean": center, "lo": center - half, "hi": center + half}


def run_block(preset: str, variant: str, seeds: tuple[int, ...]) -> dict:
    cfg = staff_variant(load_config().updated(PRESETS[preset]["config"]), variant)
    locations = location_template()
    records = {strategy: [] for strategy in STRATEGIES}
    for seed in seeds:
        orders = generate_orders(cfg, seed)
        for strategy in STRATEGIES:
            metrics = Simulation(cfg, orders, locations, strategy).run()["metrics"]
            records[strategy].append({key: metrics[key] for key in METRICS})
    return {"preset": preset, "variant": variant,
            "staff": {"pickers": cfg.ground_workers + cfg.high_workers + cfg.flex_workers,
                      "lifts": cfg.lifts, "packers": cfg.packers},
            "fixed": {"ground": cfg.ground_workers + (cfg.fixed_home == "ground"),
                      "high": cfg.high_workers + (cfg.fixed_home == "high")},
            "records": records}


def calculate(output: Path, repeats: int = 32, workers: int = 4) -> dict:
    if repeats < 2:
        raise ValueError("Нужно хотя бы две реплики.")
    output.mkdir(parents=True, exist_ok=True)
    seeds = tuple(170141 + 727 * r for r in range(repeats))
    tasks = list(product(PRESETS, STAFF_VARIANTS))
    records = {}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(run_block, preset, variant, seeds) for preset, variant in tasks]
        for future in futures:
            block = future.result()
            records[block["preset"], block["variant"]] = block
            print(f'{block["preset"]:>8} / {block["variant"]:<6} · {repeats} смен', flush=True)

    fields = ("preset", "variant", "strategy", "pickers", "lifts", "packers")
    blocks = []
    with ((output / "replications.csv").open("w", encoding="utf-8-sig", newline="") as rep_handle,
          (output / "summary.csv").open("w", encoding="utf-8-sig", newline="") as summary_handle):
        rep = csv.DictWriter(rep_handle, fields + ("seed",) + METRICS)
        summary = csv.DictWriter(summary_handle, fields + ("otd_lo", "otd_hi", "delta_otd",
                                                            "delta_lo", "delta_hi") + METRICS)
        rep.writeheader()
        summary.writeheader()
        for (preset, variant), block in records.items():
            base = records[preset, "base"]["records"]
            policies = {}
            for strategy, rows in block["records"].items():
                keys = {"preset": preset, "variant": variant, "strategy": strategy, **block["staff"]}
                means = {key: mean(values) if (values := [row[key] for row in rows if row[key] is not None])
                         else None for key in METRICS}
                otd = interval([row["otd"] for row in rows])
                otd["lo"], otd["hi"] = max(0, otd["lo"]), min(1, otd["hi"])
                vs_base = interval([row["otd"] - ref["otd"] for row, ref in zip(rows, base[strategy])])
                vs_fixed = interval([row["otd"] - ref["otd"] for row, ref in
                                     zip(rows, block["records"]["fixed"])])
                policies[strategy] = {"metrics": means, "otd": otd, "vs_base": vs_base, "vs_fixed": vs_fixed}
                if strategy.startswith("all_"):
                    one_flex = block["records"][strategy.removeprefix("all_")]
                    policies[strategy]["vs_one"] = interval([row["otd"] - ref["otd"]
                                                              for row, ref in zip(rows, one_flex)])
                summary.writerow(keys | means | {"otd_lo": otd["lo"], "otd_hi": otd["hi"],
                                                 "delta_otd": vs_base["mean"], "delta_lo": vs_base["lo"],
                                                 "delta_hi": vs_base["hi"]})
                for seed, row in zip(seeds, rows):
                    rep.writerow(keys | {"seed": seed} | row)
            blocks.append({key: value for key, value in block.items() if key != "records"} | {"policies": policies})
    data = {"metadata": {"replications": repeats, "runs": len(tasks) * len(STRATEGIES) * repeats},
            "blocks": blocks}
    (output / "experiments.json").write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False),
                                            encoding="utf-8")
    print(f'Готово: {data["metadata"]["runs"]} прогонов.', flush=True)
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description="Эксперименты с нагрузкой, управлением и ресурсами склада.")
    parser.add_argument("--output", type=Path, default=RESULTS)
    parser.add_argument("--replications", type=int)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    calculate(RESULTS / "quick" if args.quick and args.output == RESULTS else args.output,
              args.replications or (4 if args.quick else 32), args.workers)


if __name__ == "__main__":
    main()


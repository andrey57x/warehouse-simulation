from __future__ import annotations

from dataclasses import replace

from .input_data import Config


PRESETS = {
    "balance": {"label": "Обычная смена", "note": "Смешанный спрос без сильной перегрузки.",
                "config": {"arrival_rate": .46, "demand_mix": "balanced", "lifts": 2}},
    "ground": {"label": "90% на ярусе 1", "note": "Много наземной работы. Проверяем, помогает ли ещё один комплектовщик.",
               "config": {"arrival_rate": 1.27, "demand_mix": "ground", "lifts": 1, "fixed_home": "ground"}},
    "tier2": {"label": "90% на ярусе 2", "note": "Высотный отбор ограничен одним подъёмником.",
              "config": {"arrival_rate": .70, "demand_mix": "tier2", "lifts": 1}},
    "tier3": {"label": "90% на ярусе 3", "note": "Высотный пик. Проверяем, выдержит ли смена нагрузку с двумя подъёмниками.",
              "config": {"arrival_rate": 1.13, "demand_mix": "tier3", "lifts": 2}},
    "shift": {"label": "Спрос меняет ярус", "note": "Сначала около 90% на ярусе 1. Около 11:05 спрос смещается на ярус 3.",
              "config": {"arrival_rate": .99, "demand_mix": "shift", "lifts": 2}},
    "packing": {"label": "Очередь на упаковку", "note": "Один упаковщик при интенсивном поступлении заказов.",
                "config": {"arrival_rate": 1.03, "demand_mix": "balanced", "lifts": 2, "packers": 1}},
}
STAFF_VARIANTS = {
    "base": ("Исходный штат", 0, 0, 0),
    "worker": ("+1 комплектовщик", 1, 0, 0),
    "lift": ("+1 подъёмник", 0, 1, 0),
    "both": ("+1 комплектовщик и подъёмник", 1, 1, 0),
    "packer": ("+1 упаковщик", 0, 0, 1),
}


def staff_config(config: Config, pickers: int, lifts: int, packers: int) -> Config:
    """Reserve one swing position. Its initial zone completes the fixed roster."""
    upper_demand = (config.demand_mix in ("tier2", "tier3") or
                    (config.demand_mix == "custom" and config.tier_weights[0] <= .15))
    preferred = 3 if upper_demand else 2 if config.fixed_home == "high" else 1
    high_total = min(preferred, lifts, pickers - 1)
    flex_home = "high" if high_total >= 2 else "ground"
    fixed_high = high_total - (flex_home == "high")
    return replace(config, ground_workers=pickers - fixed_high - 1, high_workers=fixed_high,
                   flex_workers=1, fixed_home=flex_home, lifts=lifts, packers=packers)


def staff_variant(config: Config, variant: str) -> Config:
    _, extra_worker, extra_lift, extra_packer = STAFF_VARIANTS[variant]
    pickers = config.ground_workers + config.high_workers + config.flex_workers
    return staff_config(config, pickers + extra_worker, config.lifts + extra_lift,
                        config.packers + extra_packer)

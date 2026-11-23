from __future__ import annotations

import csv
import io
import json
import math
import random
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
ZONES = ("ground", "high")
LEGACY_STRATEGIES = ("fixed", "queue", "risk")
STRATEGIES = (*LEGACY_STRATEGIES, "all_queue", "all_risk")
STRATEGY_LABELS = {
    "fixed": "Закрепление",
    "queue": "Один гибкий · по очереди",
    "risk": "Один гибкий · по срокам",
    "all_queue": "Все гибкие · по очереди",
    "all_risk": "Все гибкие · по срокам",
}
DEMAND_MIXES = {
    "balanced": (.50, .30, .20),
    "ground": (.90, .06, .04),
    "tier2": (.06, .90, .04),
    "tier3": (.06, .04, .90),
}


@dataclass(frozen=True)
class Config:
    shift_minutes: int = 480
    work_days: int = 1
    shifts_per_day: int = 1
    operation_jitter_pct: float = 0
    lift_jitter_seconds: float = 0
    mood_pct: float = 0
    break_minutes: float = 0
    break_jitter_minutes: float = 0
    failure_pct_per_hour: float = 0
    repair_minutes: float = 12
    repair_jitter_minutes: float = 4
    arrivals_minutes: int = 410
    arrival_rate: float = 0.94
    high_share: float = 0.65
    profile: str = "peak"
    demand_mix: str = "legacy"
    tier_weights: tuple[float, float, float] = (.50, .30, .20)
    ground_workers: int = 1
    high_workers: int = 1
    flex_workers: int = 1
    lifts: int = 2
    packers: int = 2
    wave_orders: int = 7
    wave_wait_minutes: float = 16
    cart_units: int = 12
    transfer_minutes: float = 3
    fixed_home: str = "high"
    risk_buffer_minutes: float = 12
    ground_seconds_per_unit: float = 35
    high_seconds_per_unit: float = 55
    lift_seconds_per_tier: float = 9
    ground_speed_m_s: float = 1.05
    high_speed_m_s: float = 0.78
    route_setup_seconds: float = 24
    handoff_seconds: float = 12
    pack_setup_seconds: float = 53
    pack_seconds_per_unit: float = 19

    @property
    def shift_count(self) -> int:
        return self.work_days * self.shifts_per_day

    @property
    def horizon_minutes(self) -> int:
        return self.shift_minutes * self.shift_count

    def updated(self, values: dict) -> Config:
        allowed = {f.name for f in fields(self)}
        unknown = set(values) - allowed
        if unknown:
            raise ValueError(f"Неизвестные параметры: {', '.join(sorted(unknown))}")
        if any(isinstance(value, bool) for value in values.values()):
            raise ValueError("Числовые параметры должны быть числами.")
        if isinstance(values.get("tier_weights"), list):
            values = values | {"tier_weights": tuple(values["tier_weights"])}
        result = replace(self, **values)
        result.validate()
        return result

    def validate(self) -> None:
        bounds = {
            "shift_minutes": (60, 1440), "arrivals_minutes": (10, self.shift_minutes),
            "work_days": (1, 7), "shifts_per_day": (1, 3),
            "operation_jitter_pct": (0, 80), "lift_jitter_seconds": (0, 120), "mood_pct": (0, 50),
            "break_minutes": (0, 120), "break_jitter_minutes": (0, 60),
            "failure_pct_per_hour": (0, 99), "repair_minutes": (.1, 240), "repair_jitter_minutes": (0, 120),
            "arrival_rate": (0.02, 2.5), "high_share": (0, 1),
            "ground_workers": (1, 8), "high_workers": (1, 8), "flex_workers": (1, 4),
            "lifts": (1, 8), "packers": (1, 10), "wave_orders": (1, 35),
            "wave_wait_minutes": (1, 90), "cart_units": (1, 60),
            "transfer_minutes": (0, 40), "risk_buffer_minutes": (1, 60),
            "ground_seconds_per_unit": (2, 300), "high_seconds_per_unit": (2, 300),
            "lift_seconds_per_tier": (0, 300),
            "ground_speed_m_s": (0.1, 4), "high_speed_m_s": (0.1, 4),
            "route_setup_seconds": (0, 300), "handoff_seconds": (0, 300), "pack_setup_seconds": (0, 300),
            "pack_seconds_per_unit": (1, 180),
        }
        for name, (low, high) in bounds.items():
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f"{name}: допустимое значение от {low} до {high}.")
            if name in {
                "shift_minutes", "work_days", "shifts_per_day", "arrivals_minutes", "ground_workers", "high_workers",
                "flex_workers", "lifts", "packers", "wave_orders", "cart_units",
            } and type(value) is not int:
                raise ValueError(f"{name}: требуется целое число.")
        if self.shift_minutes * self.shifts_per_day > 1440:
            raise ValueError("Смены одного рабочего дня должны укладываться в 24 часа.")
        if self.profile not in ("peak", "flat"):
            raise ValueError("Профиль должен быть peak или flat.")
        if self.demand_mix not in ("legacy", "shift", "custom", *DEMAND_MIXES):
            raise ValueError("Неизвестное распределение спроса по ярусам.")
        if (not isinstance(self.tier_weights, tuple) or len(self.tier_weights) != 3
                or any(type(weight) not in (int, float) or not 0 <= weight <= 1
                       for weight in self.tier_weights)
                or not math.isclose(sum(self.tier_weights), 1, abs_tol=1e-8)):
            raise ValueError("Задайте три доли спроса по ярусам. Их сумма должна быть 100 %.")
        if self.fixed_home not in ZONES:
            raise ValueError("Начальный участок должен быть ground или high.")


@dataclass(frozen=True)
class Location:
    sku: str
    tier: int
    aisle: int
    bay: int

    @property
    def zone(self) -> str:
        return "ground" if self.tier == 1 else "high"

    @property
    def point(self) -> tuple[int, int]:
        return ((7 if self.zone == "ground" else 33) + 6 * (self.aisle - 1),
                5 + 3 * (self.bay - 1))


@dataclass(frozen=True)
class Line:
    sku: str
    units: int
    factor: float = 1


@dataclass(frozen=True)
class Order:
    id: str
    arrival: int
    due: int
    lines: tuple[Line, ...]
    pack_factor: float = 1

    @property
    def units(self) -> int:
        return sum(line.units for line in self.lines)


def load_config(path: Path | None = None) -> Config:
    if path is None:
        path = DATA / "config.json"
    return Config().updated(json.loads(path.read_text(encoding="utf-8-sig")))


def location_template() -> dict[str, Location]:
    result = {}
    for tier in (1, 2, 3):
        for aisle in (1, 2, 3):
            for bay in range(1, 6):
                sku = f"T{tier}-{aisle}{bay}"
                result[sku] = Location(sku, tier, aisle, bay)
    return result


def csv_rows(contents: str, columns: set[str]):
    reader = csv.DictReader(io.StringIO(contents.lstrip("\ufeff")))
    if not reader.fieldnames or not columns <= set(reader.fieldnames):
        raise ValueError(f"В CSV нужны столбцы {', '.join(sorted(columns))}.")
    for number, row in enumerate(reader, start=2):
        if any(row.get(key) is None or not row[key].strip() for key in columns):
            raise ValueError(f"Пустое обязательное значение в строке CSV {number}.")
        yield number, {key: row[key].strip() for key in columns}


def read_locations(contents: str) -> dict[str, Location]:
    locations = {}
    for number, row in csv_rows(contents, {"sku", "tier", "aisle", "bay"}):
        try:
            location = Location(row["sku"], int(row["tier"]), int(row["aisle"]), int(row["bay"]))
        except ValueError as exc:
            raise ValueError(f"Координаты размещения в строке {number} должны быть целыми.") from exc
        if location.tier not in (1, 2, 3) or not 1 <= location.aisle <= 3 or not 1 <= location.bay <= 5:
            raise ValueError(f"Ярус, проход или ячейка вне схемы склада в строке {number}.")
        if location.sku in locations:
            raise ValueError(f"Повторный SKU в размещении: {location.sku}.")
        locations[location.sku] = location
    if not locations:
        raise ValueError("Таблица размещения пуста.")
    return locations


def read_orders(contents: str, locations: dict[str, Location], config: Config) -> list[Order]:
    grouped: dict[str, tuple[int, int, list[Line]]] = {}
    total_units = 0
    for number, row in csv_rows(contents, {"order_id", "arrival_min", "deadline_min", "sku", "qty"}):
        try:
            a, d = float(row["arrival_min"]), float(row["deadline_min"])
            if not math.isfinite(a) or not math.isfinite(d) or not 0 <= a <= d <= config.horizon_minutes + 10080:
                raise ValueError()
            arrival, due = round(a * 60), round(d * 60)
            units = int(row["qty"])
            if arrival >= config.horizon_minutes * 60 or not 1 <= units <= 300:
                raise ValueError()
        except ValueError as exc:
            raise ValueError(f"Проверьте время и количество в строке заказов {number}.") from exc
        if row["sku"] not in locations:
            raise ValueError(f"У SKU {row['sku']} отсутствует размещение.")
        order_id = row["order_id"]
        if len(order_id) > 64:
            raise ValueError(f"Слишком длинный идентификатор заказа в строке {number}.")
        a0, d0, lines = grouped.setdefault(order_id, (arrival, due, []))
        if (a0, d0) != (arrival, due):
            raise ValueError(f"У строк заказа {order_id} различаются сроки.")
        total_units += units
        if total_units > 20000 or len(grouped) > 2500:
            raise ValueError("Граница одного прогона: 2500 заказов и 20 000 единиц.")
        lines.append(Line(row["sku"], units))
    if not grouped:
        raise ValueError("Таблица заказов пуста.")
    return sorted((Order(k, a, d, tuple(lines)) for k, (a, d, lines) in grouped.items()),
                  key=lambda order: (order.arrival, order.id))


def generate_orders(config: Config, seed: int) -> list[Order]:
    if config.shift_count == 1:
        return generate_shift_orders(config, seed)
    rng = random.Random(f"{seed}:shifts")
    orders = []
    for index in range(config.shift_count):
        offset = index * config.shift_minutes * 60
        shift_orders = generate_shift_orders(config, seed if index == 0 else rng.getrandbits(48))
        orders.extend(replace(order, id=f"С{index+1:02d}-{order.id}",
                              arrival=order.arrival + offset, due=order.due + offset)
                      for order in shift_orders)
    return orders


def generate_shift_orders(config: Config, seed: int) -> list[Order]:
    arrivals = random.Random(seed)
    marks = random.Random(seed * 23 + 73021)
    services = random.Random(seed * 107 + 3079)
    locations = location_template()
    ground = [sku for sku, loc in locations.items() if loc.zone == "ground"]
    high = [sku for sku, loc in locations.items() if loc.zone == "high"]
    tiers = [[sku for sku, loc in locations.items() if loc.tier == tier] for tier in (1, 2, 3)]
    placement = random.Random(seed * 31 + 18481)
    bands = [(0, 0.25, 0.8), (0.25, 0.48, 1.48),
             (0.48, 0.70, 0.79), (0.70, 0.88, 1.12), (0.88, 1, 0.70)]
    if config.profile == "flat":
        bands = [(0, 1, 1)]
    norm = sum((right - left) * weight for left, right, weight in bands)
    orders = []
    for left, right, weight in bands:
        t = config.arrivals_minutes * left
        end = config.arrivals_minutes * right
        while True:
            t += arrivals.expovariate(config.arrival_rate * weight / norm)
            if t >= end:
                break
            deadline = round(t * 60) + round(
                (marks.triangular(28, 57, 38) if marks.random() < 0.31
                 else marks.triangular(49, 112, 73)) * 60
            )
            count = marks.choices((1, 2, 3, 4), weights=(35, 34, 22, 9))[0]
            upper = marks.random() < config.high_share
            layout_flags = [upper] + [marks.random() < 0.58 for _ in range(count - 1)]
            items = []
            mix = config.demand_mix
            if mix == "shift":
                mix = "ground" if t < config.arrivals_minutes * .45 else "tier3"
            for flag in layout_flags:
                sku_ground = marks.choice(ground)
                sku_high = marks.choice(high)
                units = marks.choices((1, 2, 3), weights=(75, 20, 5))[0]
                sku = sku_high if upper and flag else sku_ground
                if mix != "legacy":
                    weights = config.tier_weights if mix == "custom" else DEMAND_MIXES[mix]
                    stock = placement.choices(tiers, weights=weights)[0]
                    sku = placement.choice(stock)
                items.append(Line(sku, units, services.triangular(0.80, 1.25, 1)))
            orders.append(Order(f"Z{len(orders) + 1:04}", round(t * 60), deadline,
                                tuple(items), services.triangular(0.85, 1.24, 1)))
    return orders


def write_input_templates(config: Config, seed: int = 4327) -> None:
    DATA.mkdir(exist_ok=True)
    (DATA / "config.json").write_text(json.dumps(asdict(config), ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8")
    locations = location_template()
    with (DATA / "locations.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("sku", "tier", "aisle", "bay"))
        writer.writerows((loc.sku, loc.tier, loc.aisle, loc.bay) for loc in locations.values())
    with (DATA / "orders_demo.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("order_id", "arrival_min", "deadline_min", "sku", "qty"))
        for order in generate_orders(config, seed):
            writer.writerows((order.id, f"{order.arrival / 60:.6f}", f"{order.due / 60:.6f}",
                              line.sku, line.units) for line in order.lines)

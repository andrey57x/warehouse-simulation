from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from random import Random
from statistics import mean

import simpy

from .input_data import Config, Location, Order, STRATEGIES, ZONES


HUBS = {"ground": (20, 23), "high": (34, 23), "pack": (27, 28)}
ZONE_LABELS = {"ground": "Наземный участок", "high": "Высотный участок"}
Point = tuple[int, int]


@dataclass
class Worker:
    id: str
    kind: str
    zone: str
    job: dict | None = None
    pace: float = 1
    pending_break: int = 0
    break_until: int = 0
    crew: int = 1

    def available(self, now: int) -> bool:
        return self.job is None and self.break_until <= now


@dataclass
class Route:
    id: str
    wave_id: str
    zone: str
    units: int
    duration: int
    estimate: int
    path: list[Point]
    due: int
    steps: list[dict]


@dataclass
class Wave:
    id: str
    order_ids: list[str]
    released_at: int
    open_routes: set[str] = field(default_factory=set)
    picked: int = 0
    ready_at: int | None = None


def distance(a: Point, b: Point) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def variation(nominal: float, tolerance: float, rng: Random) -> float:
    if not nominal or not tolerance:
        return nominal
    return rng.uniform(max(0, nominal - tolerance), nominal + tolerance)


def pick_route(config: Config, locations: dict[str, Location], wave_id: str,
               zone: str, items: list[tuple[str, int, float]], index: int, due: int,
               seed: int = 4327) -> Route:
    route_id = f"{wave_id}–{zone[0].upper()}{index}"
    rng = Random(f"{seed}:route:{route_id}")
    spread = config.operation_jitter_pct / 100
    path = [HUBS[zone]]
    steps = []
    actual = 0.0
    estimate = 0.0
    unit_time = config.ground_seconds_per_unit if zone == "ground" else config.high_seconds_per_unit
    speed = config.ground_speed_m_s if zone == "ground" else config.high_speed_m_s
    by_sku = {}
    for sku, units, factor in items:
        by_sku.setdefault(sku, []).append((units, factor))

    def step(point: Point, seconds: float, nominal: float, phase: str, tier: int = 0) -> None:
        nonlocal actual, estimate
        actual += seconds
        estimate += nominal
        steps.append({"end": round(actual), "seconds": seconds, "point": point, "phase": phase, "tier": tier})

    def walk(point: Point) -> None:
        if path[-1] == point:
            return
        length = distance(path[-1], point)
        step(point, length / variation(speed, speed * spread, rng), length / speed, "walk")
        path.append(point)

    setup = config.route_setup_seconds
    step(path[0], variation(setup, setup * spread, rng), setup, "prepare")
    for sku in sorted(by_sku, key=lambda key: (locations[key].point[0], -locations[key].point[1],
                                               locations[key].tier, key)):
        loc = locations[sku]
        x, y = loc.point
        if path[-1][0] != x:
            walk((path[-1][0], 20))
            walk((x, 20))
        walk((x, y))
        lift_per_tier = config.lift_seconds_per_tier
        lift = lift_per_tier * (loc.tier - 1)
        if lift:
            step(loc.point, sum(variation(lift_per_tier, config.lift_jitter_seconds, rng)
                                for _ in range(loc.tier - 1)), lift, "lift", loc.tier)
        rows = by_sku[sku]
        nominal = sum(units * unit_time for units, _ in rows)
        if spread:
            duration = sum(variation(unit_time, unit_time * spread, rng)
                           for units, _ in rows for _ in range(units))
        else:
            duration = sum(units * unit_time * factor for units, factor in rows)
        step(loc.point, duration, nominal, "take", loc.tier)
    walk((path[-1][0], 20))
    walk((HUBS[zone][0], 20))
    walk(HUBS[zone])
    handoff = config.handoff_seconds
    step(HUBS[zone], variation(handoff, handoff * spread, rng), handoff, "drop")
    qty = sum(units for _, units, _ in items)
    return Route(route_id, wave_id, zone, qty, max(1, round(actual)),
                 max(1, round(estimate)), path, due, steps)


class Simulation:
    def __init__(self, config: Config, orders: list[Order], locations: dict[str, Location],
                 strategy: str, trace: bool = False, seed: int = 4327):
        config.validate()
        if strategy not in STRATEGIES:
            raise ValueError("Выберите стратегию распределения.")
        if len({o.id for o in orders}) != len(orders):
            raise ValueError("Идентификаторы заказов должны быть уникальными.")
        self.cfg = config
        self.strategy = strategy
        self.trace = trace
        self.env = simpy.Environment()
        self.seed = seed
        self.spread = config.operation_jitter_pct / 100
        self.shift_seconds = config.shift_minutes * 60
        self.end = config.horizon_minutes * 60
        self.shift_index = 0
        self.orders = {o.id: o for o in orders}
        self.locations = locations
        self.actions: list[tuple] = []
        self.sequence = 0
        self.workers = [
            *(Worker(f"Н{i + 1}", "dedicated", "ground") for i in range(config.ground_workers)),
            *(Worker(f"В{i + 1}", "dedicated", "high") for i in range(config.high_workers)),
            *(Worker(f"У{i + 1}", "flex", config.fixed_home) for i in range(config.flex_workers)),
            *(Worker(f"П{i + 1}", "packer", "pack") for i in range(config.packers)),
        ]
        if strategy in ("all_queue", "all_risk"):
            for index, worker in enumerate((w for w in self.workers if w.kind != "packer"), start=1):
                worker.kind = "flex"
                worker.id = f"К{index}"
        self.lifts = {f"Л{i + 1}": None for i in range(config.lifts)}
        self.lift_rng = {lift: Random(f"{seed}:failure:{lift}") for lift in self.lifts}
        self.repair_rng = {lift: Random(f"{seed}:repair:{lift}") for lift in self.lifts}
        self.down_lifts: set[str] = set()
        self.incoming: list[str] = []
        self.waves: dict[str, Wave] = {}
        self.routes: dict[str, Route] = {}
        self.open_waves: set[str] = set()
        self.partial_waves: set[str] = set()
        self.queues: dict[str, list[Route]] = {zone: [] for zone in ZONES}
        self.packing: list[str] = []
        self.order_status: dict[str, str] = {}
        self.order_waves: dict[str, str] = {}
        self.shipped: dict[str, int] = {}
        self.pack_times = {
            o.id: max(1, round((config.pack_setup_seconds + config.pack_seconds_per_unit * o.units)
                               * o.pack_factor)) for o in orders
        }
        self.pack_estimates = {
            o.id: max(1, round(config.pack_setup_seconds + config.pack_seconds_per_unit * o.units)) for o in orders
        }
        self.late: set[str] = set()
        self.missed_stages: Counter[str] = Counter()
        self.due_seen = 0
        self.punctual_seen = 0
        self.items_picked = 0
        self.timer_token = 0
        self.counts: Counter[str] = Counter()
        self.areas: Counter[str] = Counter()
        self.peaks: Counter[str] = Counter()
        self.events: list[dict] = []
        self.frames: list[dict] = []
        self.chart: list[dict] = []
        self.sample_due = False
        if config.shift_count > 1 or config.mood_pct or config.break_minutes:
            for index in range(config.shift_count):
                self.schedule(index * self.shift_seconds, 1, self.begin_shift, index)
        for order in orders:
            self.schedule(order.arrival, 2, self.arrival, order.id)
            if order.due <= self.end:
                self.schedule(order.due, 3, self.deadline, order.id)
        if self.trace:
            for t in range(0, self.end + 1, 180):
                self.schedule(t, 4, self.sample)
            if self.end % 180:
                self.schedule(self.end, 4, self.sample)

    @property
    def now(self) -> int:
        return self.env.now

    def schedule(self, time: int, phase: int, action, *args) -> None:
        if not self.now <= time:
            raise AssertionError("Попытка запланировать событие в прошлом.")
        self.sequence += 1
        task = (phase, self.sequence, action, args)
        event = self.env.timeout(time - self.now)
        event.callbacks.append(lambda _: self.actions.append(task))

    def log(self, event_type: str, title: str, detail: str, **fields) -> None:
        if self.trace:
            self.events.append({"t": self.now, "type": event_type, "title": title,
                                "detail": detail, **fields})

    def begin_shift(self, index: int) -> None:
        self.shift_index = index
        crew = index % self.cfg.shifts_per_day + 1
        day = index // self.cfg.shifts_per_day + 1
        self.log("shift", f"День {day} · смена {crew}", "Бригада приняла текущие заказы.")
        for slot, worker in enumerate(self.workers):
            worker.crew = crew
            role_slot = worker.id if worker.kind == "packer" else f"К{slot + 1}"
            rng = Random(f"{self.seed}:worker:{index}:{role_slot}")
            mood = self.cfg.mood_pct / 100
            worker.pace = 1 + rng.uniform(-mood, mood)
            worker.pending_break = 0
            if not self.cfg.break_minutes:
                continue
            stagger = (slot / max(1, len(self.workers) - 1) - .5) * self.shift_seconds * .25
            offset = self.shift_seconds * .5 + stagger + rng.uniform(-300, 300)
            length = variation(self.cfg.break_minutes, self.cfg.break_jitter_minutes, rng)
            self.schedule(self.now + round(offset), 1, self.request_break, worker, round(length * 60))

    def request_break(self, worker: Worker, length: int) -> None:
        worker.pending_break = length

    def begin_breaks(self) -> None:
        boundary = (self.shift_index + 1) * self.shift_seconds
        for worker in self.workers:
            if not worker.pending_break or not worker.available(self.now):
                continue
            length = min(worker.pending_break, boundary - self.now)
            worker.pending_break = 0
            if length <= 0:
                continue
            worker.break_until = self.now + length
            self.counts["breaks"] += 1
            self.log("break", f"{worker.id} ушёл на перерыв", f"{length / 60:.1f} мин.", worker=worker.id)
            self.schedule(worker.break_until, 0, self.end_break, worker)

    def end_break(self, worker: Worker) -> None:
        self.log("break", f"{worker.id} вернулся с перерыва", "Сотрудник доступен.", worker=worker.id)

    def arrival(self, order_id: str) -> None:
        self.order_status[order_id] = "intake"
        self.incoming.append(order_id)
        order = self.orders[order_id]
        if len(self.incoming) == 1:
            self.timer_token += 1
            rng = Random(f"{self.seed}:wave:{order_id}")
            nominal = self.cfg.wave_wait_minutes
            self.schedule(self.now + max(1, round(60 * variation(nominal, nominal * self.spread, rng))), 1,
                          self.wave_timeout, self.timer_token)
        self.log("arrival", f"Поступил заказ {order_id}",
                 f"{order.units} ед. · срок {order.due / 60:.0f} мин.", order=order_id)
        if len(self.incoming) == self.cfg.wave_orders:
            self.release_wave("По размеру партии")

    def wave_timeout(self, token: int) -> None:
        if token == self.timer_token and self.incoming:
            self.release_wave("По таймеру ожидания")

    def release_wave(self, cause: str) -> None:
        wave_id = f"ВЛ-{len(self.waves) + 1:02}"
        wave = Wave(wave_id, self.incoming, self.now)
        self.incoming = []
        self.waves[wave_id] = wave
        self.open_waves.add(wave_id)
        items = {zone: [] for zone in ZONES}
        due = min(self.orders[oid].due for oid in wave.order_ids)
        for order_id in wave.order_ids:
            self.order_status[order_id] = "picking"
            self.order_waves[order_id] = wave_id
            for line in self.orders[order_id].lines:
                zone = self.locations[line.sku].zone
                items[zone].append((line.sku, line.units, line.factor))
        for zone in ZONES:
            current, occupied, trip = [], 0, 1
            for sku, units, factor in sorted(items[zone], key=lambda row: (
                    self.locations[row[0]].aisle, self.locations[row[0]].bay, row[0])):
                while units:
                    accepted = min(units, self.cfg.cart_units - occupied)
                    current.append((sku, accepted, factor))
                    occupied += accepted
                    units -= accepted
                    if occupied == self.cfg.cart_units:
                        self.enqueue(pick_route(self.cfg, self.locations, wave_id, zone, current, trip, due,
                                                self.seed), wave)
                        current, occupied, trip = [], 0, trip + 1
            if current:
                self.enqueue(pick_route(self.cfg, self.locations, wave_id, zone, current, trip, due, self.seed),
                             wave)
        self.log("wave", f"Выпущена {wave_id}",
                 f"{cause} · {len(wave.order_ids)} заказов · {len(wave.open_routes)} маршрутов.", wave=wave_id)

    def enqueue(self, route: Route, wave: Wave) -> None:
        self.routes[route.id] = route
        wave.open_routes.add(route.id)
        self.queues[route.zone].append(route)

    def deadline(self, order_id: str) -> None:
        self.due_seen += 1
        if order_id in self.shipped:
            self.punctual_seen += 1
        else:
            self.late.add(order_id)
            status = self.order_status[order_id]
            stage = {"intake": "ожидание выпуска волны", "picking": "отбор и накопление",
                     "pack_queue": "очередь на упаковку", "packing": "упаковка"}[status]
            self.missed_stages[status] += 1
            self.log("deadline", f"Истёк срок {order_id}", f"На момент срока: {stage}.",
                     order=order_id, stage=status)

    def lift(self) -> str | None:
        return next((key for key, worker in self.lifts.items() if worker is None), None)

    def sorted_queues(self) -> None:
        for queue in self.queues.values():
            queue.sort(key=lambda job: (job.due, self.waves[job.wave_id].released_at, job.id))

    def dispatch(self) -> None:
        self.begin_breaks()
        self.sorted_queues()
        self.packing.sort(key=lambda oid: (self.orders[oid].due, self.orders[oid].arrival, oid))
        for worker in self.workers:
            if worker.kind == "packer" and worker.available(self.now) and self.packing:
                self.start_pack(worker, self.packing.pop(0))
        for worker in self.workers:
            if worker.kind == "dedicated" and worker.available(self.now):
                queue = self.queues[worker.zone]
                if queue and (worker.zone != "high" or self.lift() is not None):
                    self.start_route(worker, queue[0])
        idle = [worker for worker in self.workers if worker.kind == "flex" and worker.available(self.now)]
        if self.strategy == "fixed":
            for worker in idle:
                queue = self.queues[worker.zone]
                if queue and (worker.zone != "high" or self.lift() is not None):
                    self.start_route(worker, queue[0], "По плану смены")
            return

        while idle:
            candidates = [zone for zone in ZONES if self.queues[zone] and
                          (zone != "high" or self.lift() is not None)]
            if not candidates:
                return
            zone_scores = self.dispatch_scores(candidates)
            transfer = self.cfg.transfer_minutes
            risk = self.strategy in ("risk", "all_risk")

            def score(worker, zone):
                urgency, pressure = zone_scores[zone]
                move = transfer if zone != worker.zone else 0
                return (urgency - move * 2 if risk else 0, pressure - move, -move)

            worker, zone = max(((worker, zone) for worker in idle for zone in candidates),
                               key=lambda pair: score(*pair))
            urgency, pressure = zone_scores[zone]
            rationale = (f"Оценка срочности {urgency:.1f} мин · нагрузка {pressure:.1f} мин на сотрудника" if risk
                         else f"Нагрузка {pressure:.1f} мин на сотрудника с учётом занятых коллег")
            self.start_route(worker, self.queues[zone][0], rationale)
            idle.remove(worker)

    def dispatch_scores(self, candidates: list[str]) -> dict:
        active = [w for w in self.workers if w.job and w.job["type"] == "pick"]
        active_routes = {w.job["route"]: max(0, w.job["estimated_finish"] - self.now) for w in active}
        packing = sum(self.pack_estimates[oid] for oid in self.packing)
        packing += sum(max(0, w.job["estimated_finish"] - self.now)
                       for w in self.workers if w.kind == "packer" and w.job)

        scores = {}
        for zone in candidates:
            queue = self.queues[zone]
            first = queue[0]
            busy = sum(w.zone == zone for w in active)
            pressure = sum(route.estimate for route in queue) / (busy + 1) / 60
            wave = self.waves[first.wave_id]
            parallel = max((active_routes.get(rid, self.routes[rid].estimate) for rid in wave.open_routes
                            if rid != first.id), default=0)
            urgent = min(wave.order_ids, key=lambda oid: (self.orders[oid].due, oid))
            predicted = max(first.estimate, parallel) + packing / self.cfg.packers + self.pack_estimates[urgent]
            slack = (self.orders[urgent].due - self.now - predicted) / 60
            guard = self.cfg.risk_buffer_minutes
            urgency = min(2 * guard, max(0.0, guard - slack))
            scores[zone] = urgency, pressure
        return scores

    def start_route(self, worker: Worker, route: Route, rationale: str = "") -> None:
        self.queues[route.zone].remove(route)
        before = worker.zone
        moved = before != route.zone
        rng = Random(f"{self.seed}:transfer:{route.id}")
        nominal_transfer = self.cfg.transfer_minutes * 60
        transfer = round(variation(nominal_transfer, nominal_transfer * self.spread, rng) / worker.pace) if moved else 0
        equipment = self.lift() if route.zone == "high" else None
        if route.zone == "high":
            if equipment is None:
                raise AssertionError("Высотный маршрут назначен без подъёмника.")
            self.lifts[equipment] = worker
        worker.zone = route.zone
        elapsed = 0.0
        steps = []
        for step in route.steps:
            elapsed += step["seconds"] if step["phase"] == "lift" else step["seconds"] / worker.pace
            steps.append({key: value for key, value in (step | {"end": round(elapsed)}).items()
                          if key != "seconds"})
        worker.job = {"type": "pick", "wave": route.wave_id, "route": route.id,
                      "start": self.now, "move_end": self.now + transfer,
                      "finish": self.now + transfer + max(1, round(elapsed)),
                      "estimated_finish": self.now + transfer + round(route.estimate / worker.pace),
                      "path": route.path, "steps": steps, "equipment": equipment, "repairs": [],
                      "move_path": [HUBS[before], (HUBS[before][0], 21),
                                    (HUBS[route.zone][0], 21), HUBS[route.zone]],
                      "units": route.units}
        if moved:
            self.counts["switches"] += 1
            if transfer:
                self.schedule(self.now + transfer, 0, self.transfer_done, worker)
        self.counts[f"routes_{route.zone}"] += 1
        self.schedule_route_completion(worker, route)
        if equipment:
            self.schedule_failure(worker, route, worker.job["move_end"])
        if worker.kind == "flex":
            title = f"{worker.id} переходит на {'высотный' if route.zone == 'high' else 'наземный'}" if moved \
                else f"{worker.id} берёт маршрут на участке"
            self.log("switch" if moved else "decision", title,
                     f"{rationale} · {route.wave_id}" + (f" · переход {transfer / 60:g} мин." if moved else "."),
                     worker=worker.id, zone=route.zone, wave=route.wave_id)
        self.log("pick", f"Назначен маршрут {route.id}",
                 f"{worker.id} · {route.units} ед." + (f" · {equipment} зарезервирован" if equipment else ""),
                 worker=worker.id, wave=route.wave_id, zone=route.zone)

    def transfer_done(self, worker: Worker) -> None:
        self.log("pick", f"{worker.id} прибыл на участок", ZONE_LABELS[worker.zone],
                 worker=worker.id, zone=worker.zone)

    def schedule_route_completion(self, worker: Worker, route: Route) -> None:
        finish = worker.job["finish"]
        self.schedule(finish, 0, self.finish_route, worker, route, finish)

    def schedule_failure(self, worker: Worker, route: Route, after: int) -> None:
        probability = self.cfg.failure_pct_per_hour / 100
        if not probability:
            return
        job = worker.job
        equipment = job["equipment"]
        rate = -math.log1p(-probability) / 3600
        moment = after + max(1, math.ceil(self.lift_rng[equipment].expovariate(rate)))
        if moment < job["finish"]:
            self.schedule(moment, 0, self.break_lift, worker, route)

    def break_lift(self, worker: Worker, route: Route) -> None:
        job = worker.job
        equipment = job["equipment"]
        length = max(1, round(60 * variation(self.cfg.repair_minutes,
                                            self.cfg.repair_jitter_minutes, self.repair_rng[equipment])))
        self.down_lifts.add(equipment)
        worker.job = job | {"finish": job["finish"] + length,
                            "estimated_finish": job["estimated_finish"] + length,
                            "repairs": [*job["repairs"], (self.now, self.now + length)]}
        self.counts["failures"] += 1
        self.log("repair", f"{equipment} вышел из строя",
                 f"{worker.id} ремонтирует подъёмник. Маршрут остановлен на {length/60:.1f} мин.",
                 worker=worker.id)
        self.schedule(self.now + length, 0, self.finish_repair, worker, route)
        self.schedule_route_completion(worker, route)

    def finish_repair(self, worker: Worker, route: Route) -> None:
        equipment = worker.job["equipment"]
        self.down_lifts.remove(equipment)
        self.log("repair", f"{equipment} снова работает", f"{worker.id} продолжает маршрут.",
                 worker=worker.id)
        self.schedule_failure(worker, route, self.now)

    def finish_route(self, worker: Worker, route: Route, expected_finish: int) -> None:
        if not worker.job or worker.job["route"] != route.id or worker.job["finish"] != expected_finish:
            return
        wave = self.waves[route.wave_id]
        equipment = worker.job["equipment"]
        if equipment:
            self.lifts[equipment] = None
        worker.job = None
        wave.open_routes.remove(route.id)
        wave.picked += route.units
        self.items_picked += route.units
        self.log("buffer", f"Маршрут {route.id} завершён", f"{route.units} ед. доставлено в накопитель.",
                 wave=wave.id, zone=route.zone, worker=worker.id, units=route.units)
        if not wave.open_routes:
            self.open_waves.remove(wave.id)
            self.partial_waves.discard(wave.id)
            wave.ready_at = self.now
            self.areas["wave_collection_seconds"] += self.now - wave.released_at
            self.counts["collected_waves"] += 1
            self.packing.extend(wave.order_ids)
            for oid in wave.order_ids:
                self.order_status[oid] = "pack_queue"
            self.log("buffer", f"{wave.id} собрана полностью",
                     f"На упаковку передано {len(wave.order_ids)} заказов.", wave=wave.id)
        else:
            self.partial_waves.add(wave.id)

    def start_pack(self, worker: Worker, order_id: str) -> None:
        self.order_status[order_id] = "packing"
        nominal = self.pack_estimates[order_id]
        if self.spread:
            rng = Random(f"{self.seed}:pack:{order_id}")
            setup, unit = self.cfg.pack_setup_seconds, self.cfg.pack_seconds_per_unit
            duration = variation(setup, setup * self.spread, rng)
            duration += sum(variation(unit, unit * self.spread, rng)
                            for _ in range(self.orders[order_id].units))
        else:
            duration = self.pack_times[order_id]
        worker.job = {"type": "pack", "order": order_id, "wave": self.order_waves[order_id],
                      "start": self.now, "move_end": self.now,
                      "finish": self.now + max(1, round(duration / worker.pace)),
                      "estimated_finish": self.now + max(1, round(nominal / worker.pace))}
        self.schedule(worker.job["finish"], 0, self.finish_pack, worker, order_id)
        self.log("pack", f"{order_id} на упаковке", worker.id, order=order_id, worker=worker.id)

    def finish_pack(self, worker: Worker, order_id: str) -> None:
        worker.job = None
        self.order_status[order_id] = "shipped"
        self.shipped[order_id] = self.now
        self.log("ship", f"{order_id} передан в отгрузку",
                 "В срок." if self.now <= self.orders[order_id].due else
                 f"Просрочка {(self.now - self.orders[order_id].due)/60:.1f} мин.", order=order_id)

    def sample(self) -> None:
        self.sample_due = True

    def observe(self) -> dict:
        return {"packer_busy": sum(w.kind == "packer" and w.job is not None for w in self.workers),
                "breaks_active": sum(w.break_until > self.now for w in self.workers),
                "broken_lifts": len(self.down_lifts), "shift_index": self.shift_index,
                "intake": len(self.incoming), "ground": len(self.queues["ground"]),
                "high": len(self.queues["high"]), "pack": len(self.packing),
                "buffer": len(self.partial_waves), "in_flight": len(self.open_waves),
                "arrived": len(self.order_status), "shipped": len(self.shipped),
                "late": len(self.late), "due": self.due_seen, "ontime": self.punctual_seen,
                "ground_work": round(sum(r.estimate for r in self.queues["ground"]) / 60, 2),
                "high_work": round(sum(r.estimate for r in self.queues["high"]) / 60, 2),
                "lifts": sum(worker is not None for worker in self.lifts.values())}

    def area(self, state: dict, begin: int, finish: int) -> None:
        duration = finish - begin
        for key in ("intake", "ground", "high", "buffer", "pack", "lifts", "breaks_active", "broken_lifts"):
            self.areas[key] += state[key] * duration
            self.peaks[key] = max(self.peaks[key], state[key])
        for worker in self.workers:
            job = worker.job
            if not job:
                continue
            if job["type"] == "pack":
                self.areas["packer"] += duration
            else:
                moving = max(0, min(finish, job["move_end"]) - begin)
                repairing = duration if job["equipment"] in self.down_lifts else 0
                self.areas["transfer"] += moving
                productive = duration - moving - repairing
                self.areas[f"pick_{worker.zone}"] += productive
                self.areas["pick_flex" if worker.kind == "flex" else "pick_dedicated"] += productive

    def run(self) -> dict:
        self.schedule(0, 4, self.sample)
        self.schedule(self.end, 4, self.sample)
        previous = 0
        state = self.observe()
        while self.env.peek() <= self.end:
            moment = self.env.peek()
            self.area(state, previous, moment)
            previous = moment
            self.sample_due = False
            self.actions.clear()
            while self.env.peek() == moment:
                self.env.step()
            for _, _, action, args in sorted(self.actions):
                action(*args)
            if any(phase < 4 for phase, *_ in self.actions) and self.now < self.end:
                self.dispatch()
            state = self.observe()
            if self.trace:
                if self.sample_due:
                    self.chart.append({"t": self.now, **state})
                if any(phase < 4 for phase, *_ in self.actions) or self.now in (0, self.end):
                    workers = [{"id": w.id, "kind": w.kind, "zone": w.zone, "job": w.job,
                                "pace": round(w.pace, 4), "crew": w.crew,
                                "on_break": w.break_until > self.now} for w in self.workers]
                    self.frames.append({"t": self.now, **state, "workers": workers})
        self.audit()
        return self.results(state)

    def audit(self) -> None:
        arrived_units = sum(self.orders[oid].units for oid in self.order_status)
        incoming_units = sum(self.orders[oid].units for oid in self.incoming)
        not_picked = sum(self.routes[rid].units for wave in self.waves.values() for rid in wave.open_routes)
        if arrived_units != incoming_units + not_picked + self.items_picked:
            raise AssertionError("Нарушен баланс товарных единиц.")
        if len(self.order_status) != len(self.incoming) + sum(len(w.order_ids) for w in self.waves.values()):
            raise AssertionError("Нарушен баланс заказов.")
        if any(r.units > self.cfg.cart_units for r in self.routes.values()):
            raise AssertionError("Превышена вместимость маршрута.")
        if any(w.ready_at is not None and w.picked != sum(self.orders[o].units for o in w.order_ids)
               for w in self.waves.values()):
            raise AssertionError("В упаковку передана неполная волна.")
        finished_in_time = sum(self.shipped.get(o.id, math.inf) <= o.due
                               for o in self.orders.values() if o.due <= self.end)
        if finished_in_time != self.punctual_seen or self.due_seen != len(self.late) + self.punctual_seen:
            raise AssertionError("Нарушен учёт заказов по срокам.")
        busy = [w for w in self.lifts.values() if w]
        if len({w.id for w in busy}) != len(busy):
            raise AssertionError("Комплектовщик удерживает более одного подъёмника.")
        for worker in self.workers:
            if worker.zone == "high" and worker.job and self.lifts.get(worker.job["equipment"]) is not worker:
                raise AssertionError("Нарушен баланс подъёмников.")

    def results(self, state: dict) -> dict:
        completed = [finish - self.orders[oid].arrival for oid, finish in self.shipped.items()]
        completed.sort()
        overdue = [max(0, self.shipped.get(oid, self.end) - self.orders[oid].due) for oid in self.late]
        metrics = {
            **state, "otd": self.punctual_seen / self.due_seen if self.due_seen else None,
            "mean_lead": mean(completed) / 60 if completed else None,
            "p90_lead": completed[math.ceil(0.9 * len(completed)) - 1] / 60 if completed else None,
            "mean_late_until_end": mean(overdue) / 60 if overdue else 0,
            "unfinished": len(self.order_status) - len(self.shipped),
            "failures": self.counts["failures"], "repair_min": self.areas["broken_lifts"] / 60,
            "breaks": self.counts["breaks"], "break_min": self.areas["breaks_active"] / 60,
            "switches": self.counts["switches"], "transfer_min": self.areas["transfer"] / 60,
            "util_lifts": self.areas["lifts"] / (self.cfg.lifts * self.end),
            "util_pack": self.areas["packer"] / (self.cfg.packers * self.end),
            "util_pick": (self.areas["pick_flex"] + self.areas["pick_dedicated"] + self.areas["transfer"]) /
                         ((self.cfg.flex_workers + self.cfg.ground_workers + self.cfg.high_workers) * self.end),
            "util_flex_pick": self.areas["pick_flex"] /
                              (sum(w.kind == "flex" for w in self.workers) * self.end),
            "util_dedicated_pick": self.areas["pick_dedicated"] /
                                   (max(1, sum(w.kind == "dedicated" for w in self.workers)) * self.end),
            "missed_intake": self.missed_stages["intake"], "missed_pick": self.missed_stages["picking"],
            "missed_pack": self.missed_stages["pack_queue"] + self.missed_stages["packing"],
            "avg_ground_q": self.areas["ground"] / self.end, "avg_high_q": self.areas["high"] / self.end,
            "avg_pack_q": self.areas["pack"] / self.end, "avg_buffer": self.areas["buffer"] / self.end,
            "peak_ground_q": self.peaks["ground"], "peak_high_q": self.peaks["high"],
            "peak_pack_q": self.peaks["pack"], "peak_buffer": self.peaks["buffer"],
            "mean_wave_collect": self.areas["wave_collection_seconds"] /
                                 (60 * self.counts["collected_waves"]) if self.counts["collected_waves"] else None,
            "waves": len(self.waves), "collected_waves": self.counts["collected_waves"],
        }
        answer = {"strategy": self.strategy, "horizon": self.end, "metrics": metrics}
        if self.trace:
            answer.update({"events": self.events, "frames": self.frames, "history": self.chart,
                           "orders": [{"id": oid, "arrival": self.orders[oid].arrival, "due": self.orders[oid].due,
                                       "units": self.orders[oid].units, "status": status,
                                       "wave": self.order_waves.get(oid), "shipped": self.shipped.get(oid)}
                                      for oid, status in self.order_status.items()]})
        return answer

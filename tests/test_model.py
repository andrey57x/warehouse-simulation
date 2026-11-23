from dataclasses import replace
import unittest

from warehouse.input_data import Config, Line, Order, generate_orders, location_template, read_orders
from warehouse.model import Simulation, pick_route


class WarehouseTests(unittest.TestCase):
    def setUp(self):
        self.base = replace(Config(), wave_orders=1, fixed_home="ground")
        self.locations = location_template()

    def simulate(self, config, orders, policy="fixed"):
        return Simulation(config, orders, self.locations, policy, trace=True).run()

    def test_completion_exactly_at_deadline_is_counted_on_time(self):
        cfg = replace(self.base, pack_setup_seconds=20, pack_seconds_per_unit=10)
        route = pick_route(cfg, self.locations, "wave", "ground", [("T1-11", 1, 1)], 1, 0)
        due = route.duration + 30
        result = self.simulate(cfg, [Order("O1", 0, due, (Line("T1-11", 1),))])
        self.assertEqual(result["orders"][0]["shipped"], due)
        self.assertEqual(result["metrics"]["ontime"], 1)
        self.assertEqual(result["metrics"]["late"], 0)

    def test_packing_starts_after_both_zones_complete(self):
        result = self.simulate(self.base, [
            Order("mixed", 0, 1800, (Line("T1-11", 2), Line("T3-35", 5)))
        ])
        events = result["events"]
        route_ends = [e["t"] for e in events if e["type"] == "buffer" and "Маршрут" in e["title"]]
        pack_at = next(e["t"] for e in events if e["type"] == "pack")
        self.assertEqual(len(route_ends), 2)
        self.assertEqual(pack_at, max(route_ends))
        self.assertGreater(pack_at, min(route_ends))
        self.assertEqual(result["metrics"]["shipped"], 1)

    def test_cart_split_and_lift_capacity(self):
        cfg = replace(self.base, cart_units=12, lifts=1)
        model = Simulation(cfg, [Order("bulk", 0, 4800, (Line("T3-34", 25),))],
                           self.locations, "risk", trace=True)
        result = model.run()
        self.assertEqual(sorted(r.units for r in model.routes.values()), [1, 12, 12])
        self.assertTrue(all(frame["lifts"] <= 1 for frame in result["frames"]))
        self.assertEqual(model.items_picked, 25)

    def test_all_flexible_workers_share_ground_queue(self):
        cfg = replace(self.base, cart_units=2, transfer_minutes=1)
        orders = [Order("ground", 0, 3600, (Line("T1-11", 6),))]
        flexible = self.simulate(cfg, orders, "all_queue")
        fixed = self.simulate(cfg, orders, "fixed")
        self.assertEqual(sum(w["job"] is not None for w in flexible["frames"][0]["workers"]), 3)
        self.assertEqual(sum(w["job"] is not None for w in fixed["frames"][0]["workers"]), 2)
        self.assertLess(flexible["orders"][0]["shipped"], fixed["orders"][0]["shipped"])

    def test_extra_lift_changes_parallel_capacity_only_when_available(self):
        cfg = replace(self.base, cart_units=2, lifts=1)
        orders = [Order("upper", 0, 3600, (Line("T3-11", 6),))]
        for count in (1, 2, 3):
            result = self.simulate(replace(cfg, lifts=count), orders, "all_risk")
            self.assertEqual(max(frame["lifts"] for frame in result["frames"]), count)

    def test_route_trace_ends_with_delivery_and_actual_tier(self):
        route = pick_route(self.base, self.locations, "wave", "high", [("T3-22", 1, 1)], 1, 0)
        self.assertEqual(route.steps[-1]["phase"], "drop")
        self.assertEqual(route.steps[-1]["point"], route.path[0])
        self.assertEqual(route.steps[-1]["end"], route.duration)
        self.assertEqual([step["tier"] for step in route.steps if step["phase"] == "take"], [3])

    def test_individual_pace_redrawn_for_each_shift(self):
        cfg = replace(self.base, work_days=2, shifts_per_day=2, shift_minutes=60,
                      arrivals_minutes=55, mood_pct=5, break_minutes=8, break_jitter_minutes=2)
        result = self.simulate(cfg, [])
        self.assertEqual(result, self.simulate(cfg, []))
        shifts = [f for f in result["frames"] if f["t"] in range(0, result["horizon"], 3600)]
        self.assertEqual([f["shift_index"] for f in shifts], [0, 1, 2, 3])
        self.assertEqual([f["workers"][0]["crew"] for f in shifts], [1, 2, 1, 2])
        for shift in shifts:
            paces = [w["pace"] for w in shift["workers"]]
            self.assertEqual(len(set(paces)), len(paces))
            self.assertTrue(all(.95 <= pace <= 1.05 for pace in paces))
        self.assertEqual(len({f["workers"][0]["pace"] for f in shifts}), 4)
        self.assertEqual(result["metrics"]["breaks"], 4 * len(shifts[0]["workers"]))
        self.assertTrue(any(f["breaks_active"] for f in result["frames"]))
        self.assertTrue(all(w["job"] is None for f in result["frames"]
                            for w in f["workers"] if w["on_break"]))

    def test_order_and_deadline_carry_over_between_days(self):
        cfg = replace(self.base, work_days=2, shift_minutes=60, arrivals_minutes=55)
        orders = [Order("carry", 3580, 4400, (Line("T3-35", 4),))]
        single = self.simulate(replace(cfg, work_days=1), orders)
        weekly = self.simulate(cfg, orders)
        self.assertEqual(single["metrics"]["unfinished"], 1)
        self.assertGreater(weekly["orders"][0]["shipped"], 3600)
        self.assertEqual(weekly["metrics"]["ontime"], 1)

    def test_lift_tolerance_is_applied_to_each_level(self):
        cfg = replace(self.base, lift_seconds_per_tier=9, lift_jitter_seconds=1)
        for tier in (2, 3):
            samples = []
            for seed in range(5):
                route = pick_route(cfg, self.locations, "wave", "high",
                                   [(f"T{tier}-22", 1, 1)], 1, 0, seed)
                seconds = next(step["seconds"] for step in route.steps if step["phase"] == "lift")
                samples.append(seconds)
                self.assertGreaterEqual(seconds, 8 * (tier - 1))
                self.assertLessEqual(seconds, 10 * (tier - 1))
            self.assertEqual(len(set(samples)), len(samples))

    def test_failure_holds_worker_and_lift_until_route_resumes(self):
        cfg = replace(self.base, lifts=1, high_seconds_per_unit=60, repair_minutes=3,
                      repair_jitter_minutes=0)
        orders = [Order("repair", 0, 10000, (Line("T3-35", 25),))]
        regular = self.simulate(cfg, orders)
        result = self.simulate(replace(cfg, failure_pct_per_hour=99), orders)
        broken_frames = [f for f in result["frames"] if f["broken_lifts"]]
        self.assertTrue(broken_frames)
        for frame in broken_frames:
            self.assertEqual(frame["lifts"], 1)
            job = next(w["job"] for w in frame["workers"] if w["zone"] == "high" and w["job"])
            self.assertTrue(any(start <= frame["t"] < end for start, end in job["repairs"]))
        self.assertEqual(result["metrics"]["repair_min"], 3 * result["metrics"]["failures"])
        self.assertEqual(result["orders"][0]["shipped"] - regular["orders"][0]["shipped"],
                         60 * result["metrics"]["repair_min"])

    def test_tier_scenarios_preserve_orders_and_change_placement(self):
        orders = [generate_orders(replace(self.base, demand_mix=mix), 4327)
                  for mix in ("ground", "tier2", "tier3")]
        signature = lambda sample: [(o.id, o.arrival, o.due, o.units) for o in sample]
        self.assertTrue(all(signature(sample) == signature(orders[0]) for sample in orders))
        for tier, sample in enumerate(orders, start=1):
            share = sum(line.units for order in sample for line in order.lines
                        if self.locations[line.sku].tier == tier) / sum(order.units for order in sample)
            self.assertGreater(share, .85)

    def test_custom_demand_and_resources_reach_python_model(self):
        from warehouse.server import run_request

        result = run_request({"config": {"demand_mix": "custom", "tier_weights": [0, 0, 1],
                                          "shift_minutes": 90, "arrivals_minutes": 50, "lifts": 3,
                                          "packers": 4, "arrival_rate": .4},
                              "pickers": 5, "strategy": "all_queue"})
        self.assertEqual(result["horizon"], 90 * 60)
        self.assertEqual(result["tier_units"][:2], [0, 0])
        self.assertGreater(result["tier_units"][2], 0)
        self.assertEqual(len(result["frames"][0]["workers"]), 9)
        self.assertEqual(len(result["comparisons"]), 5)
        self.assertEqual(result["config"]["lifts"], 3)

    def test_invalid_custom_demand_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "сумма"):
            Config().updated({"demand_mix": "custom", "tier_weights": [.8, .3, .1]})

    def test_wave_timer_and_capacity_assignment_are_exogenous(self):
        cfg = replace(self.base, wave_orders=4, wave_wait_minutes=1)
        orders = [Order(str(i), i * 25, 2000, (Line("T2-22", 1),)) for i in range(5)]
        release = None
        for strategy in ("fixed", "queue", "risk"):
            result = self.simulate(cfg, orders, strategy)
            starts = [e["t"] for e in result["events"] if e["type"] == "wave"]
            self.assertEqual(starts, [60, 135])
            assignments = [(o["id"], o["wave"]) for o in result["orders"]]
            if release is not None:
                self.assertEqual(assignments, release)
            release = assignments

    def test_unfinished_due_orders_count_as_missed(self):
        cfg = replace(self.base, shift_minutes=60, arrivals_minutes=60)
        horizon = 60 * 60
        late = Order("late", horizon - 20, horizon, (Line("T3-35", 50),))
        pending = Order("pending", horizon - 20, horizon + 5, (Line("T3-35", 50),))
        result = self.simulate(cfg, [late, pending])
        self.assertEqual(result["metrics"]["unfinished"], 2)
        self.assertEqual(result["metrics"]["due"], 1)
        self.assertEqual(result["metrics"]["otd"], 0)

    def test_absent_due_orders_leave_service_rate_unset(self):
        result = self.simulate(self.base, [Order("O", 0, 30000, (Line("T1-11", 1),))])
        self.assertIsNone(result["metrics"]["otd"])

    def test_reproducible_comparison_and_trace(self):
        cfg = replace(self.base, arrival_rate=.68, wave_orders=7)
        first = generate_orders(cfg, 42)
        second = generate_orders(cfg, 42)
        self.assertEqual(first, second)
        trace = self.simulate(cfg, first, "risk")
        summary = Simulation(cfg, second, self.locations, "risk").run()
        self.assertEqual(trace["metrics"], summary["metrics"])
        self.assertEqual(trace, self.simulate(cfg, second, "risk"))

    def test_csv_rejects_conflicting_deadlines_and_unknown_sku(self):
        header = "order_id,arrival_min,deadline_min,sku,qty\n"
        with self.assertRaisesRegex(ValueError, "различаются сроки"):
            read_orders(header + "a,0,50,T1-11,2\na,0,55,T1-11,1", self.locations, self.base)
        with self.assertRaisesRegex(ValueError, "отсутствует размещение"):
            read_orders(header + "a,0,50,missing,2", self.locations, self.base)


if __name__ == "__main__":
    unittest.main()

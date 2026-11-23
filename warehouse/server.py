from __future__ import annotations

import argparse
import gzip
import json
import mimetypes
import sys
import threading
import webbrowser
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import perf_counter
from urllib.parse import urlsplit

from .input_data import (DATA, DEMAND_MIXES, ROOT, STRATEGIES, STRATEGY_LABELS, generate_orders,
                         load_config, read_locations, read_orders)
from .model import HUBS, Simulation
from .scenarios import PRESETS, STAFF_VARIANTS, staff_config, staff_variant


PUBLIC = ROOT / "web"
ROUTES = {"/": PUBLIC / "index.html", "/styles.css": PUBLIC / "styles.css",
          "/app.js": PUBLIC / "app.js", "/simulator.js": PUBLIC / "simulator.js",
          "/experiments.js": PUBLIC / "experiments.js",
          "/data/config.json": DATA / "config.json",
          "/data/orders_demo.csv": DATA / "orders_demo.csv", "/data/locations.csv": DATA / "locations.csv",
          "/results/summary.csv": ROOT / "results" / "summary.csv",
          "/results/replications.csv": ROOT / "results" / "replications.csv",
          "/api/experiments": ROOT / "results" / "experiments.json"}
MEMORY_LIMIT = 3_000_000
LIVE_DEFAULTS = {
    "operation_jitter_pct": 10, "lift_jitter_seconds": 1, "mood_pct": 5,
    "break_minutes": 15, "break_jitter_minutes": 3, "failure_pct_per_hour": 8,
}


def bootstrap() -> dict:
    locations = read_locations((DATA / "locations.csv").read_text(encoding="utf-8-sig"))
    config = load_config()
    return {"config": asdict(config), "presets": PRESETS, "strategies": STRATEGY_LABELS,
            "demand_mixes": DEMAND_MIXES, "live_defaults": LIVE_DEFAULTS,
            "staff": {key: variant[0] for key, variant in STAFF_VARIANTS.items()},
            "preset_configurations": {
                name: {key: asdict(staff_variant(config.updated(preset["config"]), key))
                       for key in STAFF_VARIANTS}
                for name, preset in PRESETS.items()
            },
            "hubs": HUBS, "locations": [asdict(loc) | {"zone": loc.zone, "point": loc.point}
                                       for loc in locations.values()]}


def run_request(body: dict, compare: bool = True) -> dict:
    if not isinstance(body, dict):
        raise ValueError("Запрос должен быть объектом JSON.")
    overrides = body.get("config", {})
    if not isinstance(overrides, dict):
        raise ValueError("Настройки должны быть объектом JSON.")
    cfg = load_config().updated(overrides)
    variant = body.get("staff")
    if variant is not None:
        if not isinstance(variant, str) or variant not in STAFF_VARIANTS:
            raise ValueError("Неизвестный вариант ресурсов.")
        cfg = staff_variant(cfg, variant)
    if "pickers" in body:
        count = body["pickers"]
        if type(count) is not int or not 3 <= count <= 8:
            raise ValueError("Допустимо от 3 до 8 комплектовщиков.")
        cfg = staff_config(cfg, count, cfg.lifts, cfg.packers)
    seed = body.get("seed", 4327)
    if type(seed) is not int or not 0 <= seed <= 2_147_483_647:
        raise ValueError("Зерно должно быть целым числом от 0 до 2 147 483 647.")
    strategy = body.get("strategy", "all_risk")
    if strategy not in STRATEGIES:
        raise ValueError("Неизвестная стратегия.")
    orders_csv, loc_csv = body.get("orders_csv"), body.get("locations_csv")
    if any(value is not None and not isinstance(value, str) for value in (orders_csv, loc_csv)):
        raise ValueError("Входные таблицы должны быть текстом CSV.")
    if loc_csv is not None and orders_csv is None:
        raise ValueError("Вместе с собственным размещением загрузите таблицу заказов.")
    locations = read_locations(loc_csv if loc_csv is not None else
                               (DATA / "locations.csv").read_text(encoding="utf-8-sig"))
    orders = read_orders(orders_csv, locations, cfg) if orders_csv is not None else generate_orders(cfg, seed)
    policies = STRATEGIES if compare else (strategy,)
    comparison = {s: Simulation(cfg, orders, locations, s, trace=s == strategy, seed=seed).run()
                  for s in policies}
    active = comparison[strategy]
    active["comparisons"] = {s: r["metrics"] for s, r in comparison.items()}
    active["config"] = asdict(cfg)
    active["seed"] = seed
    active["source"] = "csv" if orders_csv is not None else "scenario"
    active["tier_units"] = [sum(line.units for order in orders for line in order.lines
                                if locations[line.sku].tier == tier) for tier in (1, 2, 3)]
    return active


class Handler(BaseHTTPRequestHandler):
    def response(self, code: int, contents: bytes, mime="application/json; charset=utf-8") -> None:
        self.send_response(code)
        self.send_header("Content-Type", mime)
        encodings = self.headers.get("Accept-Encoding", "").split(",")
        if len(contents) > 100_000 and "gzip" in {encoding.strip() for encoding in encodings}:
            contents = gzip.compress(contents, compresslevel=2)
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(contents)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; connect-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                         "script-src 'self'; base-uri 'none'; frame-ancestors 'self'")
        self.end_headers()
        try:
            self.wfile.write(contents)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json(self, data: dict, status: int = 200) -> None:
        self.response(status, json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode())

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/api/bootstrap":
            try:
                self.json(bootstrap())
            except (ValueError, OSError) as err:
                self.json({"error": f"Проверьте файлы настроек в папке data. {err}"}, 400)
            return
        file = ROUTES.get(path)
        if file is None or not file.is_file():
            self.json({"error": "Запрошенный ресурс не найден."}, 404)
            return
        mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        if file.suffix in (".html", ".css", ".js", ".json", ".csv"):
            mime += "; charset=utf-8"
        self.response(200, file.read_bytes(), mime)

    def do_POST(self) -> None:
        if urlsplit(self.path).path != "/api/run":
            self.json({"error": "Запрошенный ресурс не найден."}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MEMORY_LIMIT:
                raise ValueError("Размер запроса должен быть меньше 3 МБ.")
            body = json.loads(self.rfile.read(length))
            started = perf_counter()
            result = run_request(body)
            result["calculation_ms"] = round((perf_counter() - started) * 1000)
            self.json(result)
        except (ValueError, TypeError, UnicodeError) as err:
            self.json({"error": str(err)}, 400)
        except Exception as err:
            print(f"Ошибка симуляции: {err}", file=sys.stderr, flush=True)
            self.json({"error": "Прогон завершился ошибкой. Подробности в консоли."}, 500)


def main() -> None:
    parser = argparse.ArgumentParser(description="Локальный интерфейс модели склада.")
    parser.add_argument("--port", type=int, default=8094)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}"
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Модель склада · {url}\nОстановка: Ctrl+C", flush=True)
    if not args.no_browser:
        threading.Timer(0.35, webbrowser.open, args=[url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

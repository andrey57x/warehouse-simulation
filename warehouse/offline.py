"""Build the browser demo with cached traces from the Python model."""
from __future__ import annotations

import base64
import gzip
import json
from concurrent.futures import ProcessPoolExecutor
from itertools import product

from .input_data import DATA, ROOT, STRATEGIES
from .server import PRESETS, PUBLIC, STAFF_VARIANTS, bootstrap, run_request


def encode(value) -> str:
    body = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return base64.b64encode(gzip.compress(body, compresslevel=5, mtime=0)).decode("ascii")


def prepare(preset: str, variant: str) -> tuple[str, dict]:
    runs = {}
    for strategy in STRATEGIES:
        run = run_request({"config": PRESETS[preset]["config"], "staff": variant, "strategy": strategy},
                          compare=False)
        run.pop("orders")
        run.pop("comparisons")
        runs[strategy] = run
    comparison = {strategy: run["metrics"] for strategy, run in runs.items()}
    return f"{preset}/{variant}", {strategy: encode(run | {"comparisons": comparison})
                                   for strategy, run in runs.items()}


def read_web(name: str) -> str:
    return (PUBLIC / name).read_text(encoding="utf-8-sig")


def build() -> None:
    with ProcessPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(prepare, preset, variant) for preset, variant in product(PRESETS, STAFF_VARIANTS)]
        traces = dict(future.result() for future in futures)
    metadata = {
        "bootstrap": bootstrap(),
        "experiments": json.loads((ROOT / "results" / "experiments.json").read_text(encoding="utf-8")),
        "files": {
            **{f"/data/{name}": (DATA / name).read_text(encoding="utf-8-sig")
               for name in ("orders_demo.csv", "locations.csv")},
            **{f"/results/{name}": (ROOT / "results" / name).read_text(encoding="utf-8-sig")
               for name in ("summary.csv", "replications.csv")},
        }
    }
    script = '''<script>
    (() => {
      const cache = new Map();
      async function decode(value) {
        const bytes = Uint8Array.from(atob(value), c => c.charCodeAt(0));
        return new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"))).json();
      }
      const original = window.fetch.bind(window);
      const meta = decode(window.warehouseMeta);
      window.fetch = async (url, options) => {
        const stored = await meta;
        const response = (value,status=200) => new Response(JSON.stringify(value),
          {status, headers:{"Content-Type":"application/json"}});
        if (url === "/api/bootstrap") return response(stored.bootstrap);
        if (url === "/api/experiments") return response(stored.experiments);
        if (url === "/api/run") {
          const {preset,staff,strategy} = JSON.parse(options.body);
          const value = window.warehouseTraces[preset+"/"+staff]?.[strategy];
          if (!value) return response({error:"Этот прогон доступен через run.cmd."},400);
          const key = [preset,staff,strategy].join("/");
          if (!cache.has(key)) {
            if (cache.size >= 6) cache.delete(cache.keys().next().value);
            cache.set(key,decode(value));
          }
          return response(await cache.get(key));
        }
        return original(url,options);
      };
      document.getElementById("custom-panel").hidden = true;
      document.getElementById("offline-note").hidden = false;
      for (const link of document.querySelectorAll("a[download]")) {
        const route = link.getAttribute("href");
        meta.then(stored => {
          const blob = new Blob(["\\ufeff",stored.files[route]],{type:"text/csv;charset=utf-8"});
          link.href = URL.createObjectURL(blob);
          link.download = route.split("/").at(-1);
        });
      }
    })();
    </script>'''
    js = []
    for name, exports in (("simulator.js", "Simulator"), ("experiments.js", "showExperiments,singleResults")):
        body = "\n".join(line.removeprefix("export ") for line in read_web(name).splitlines())
        js.append(f"const {{{exports}}} = (() => {{\n{body}\nreturn {{{exports}}};\n}})();")
    js.append("\n".join(line for line in read_web("app.js").splitlines() if not line.startswith("import ")))
    html = read_web("index.html").replace('<link rel="stylesheet" href="/styles.css">',
                                         "<style>\n" + read_web("styles.css") + "\n</style>")
    data = '<script>window.warehouseMeta="' + encode(metadata) + '";window.warehouseTraces=' + json.dumps(traces) + ';</script>'
    html = html.replace('<script type="module" src="/app.js"></script>',
                        data + script + "<script>\n" + "\n".join(js) + "\n</script>")
    (ROOT / "Warehouse_Demo.html").write_text(html, encoding="utf-8")
    print("Warehouse_Demo.html", flush=True)


if __name__ == "__main__":
    build()


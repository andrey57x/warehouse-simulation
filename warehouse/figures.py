"""Render the report's figures from the stored replication results."""

from __future__ import annotations

import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm
from matplotlib.patches import FancyBboxPatch

from .input_data import ROOT, STRATEGIES, STRATEGY_LABELS, generate_orders, load_config, location_template
from .model import HUBS, Simulation
from .scenarios import PRESETS, STAFF_VARIANTS, staff_variant


OUTPUT = ROOT / "results" / "figures"
INK = "#20373b"
GRID = "#dce7e1"
S = {"fixed": "#627e89", "queue": "#537eb1", "risk": "#c76a36"}
LABELS = {"fixed": "Закрепление", "queue": "По очереди", "risk": "По риску"}
GROUND, HIGH, PACK = "#137d69", "#507eb0", "#8c66a4"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "text.color": INK,
                     "axes.labelcolor": INK, "axes.titlecolor": INK, "axes.titlesize": 11,
                     "axes.titleweight": "bold", "xtick.color": INK, "ytick.color": INK,
                     "axes.spines.top": False, "axes.spines.right": False,
                     "axes.edgecolor": "#b5c9c2", "figure.facecolor": "white", "savefig.facecolor": "white"})


def save(fig, name: str) -> None:
    fig.savefig(OUTPUT / f"{name}.png", dpi=190, bbox_inches="tight", pad_inches=.14)
    plt.close(fig)


def box(ax, x, y, width, height, fill, edge, rounding=.2):
    patch = FancyBboxPatch((x, y), width, height, boxstyle=f"round,pad=0,rounding_size={rounding}",
                           facecolor=fill, edgecolor=edge, linewidth=.8)
    ax.add_patch(patch)


def floorplan() -> None:
    fig, ax = plt.subplots(figsize=(9, 4.3))
    ax.set(xlim=(0, 54), ylim=(34, 0))
    ax.axis("off")
    ax.set_facecolor("#f5f7f3")
    for section, label, subtitle, dx, fill, stock in (
        ("ground", "Наземный отбор", "ярус 1", 0, "#e8f2e9", "#98c2ac"),
        ("high", "Высотный отбор", "ярусы 2–3", 26, "#eaf1f6", "#a7bfd8"),
    ):
        box(ax, 1 + dx, 1, 25, 22.8, fill, "#d4e2dc")
        ax.text(2.25 + dx, 2.5, label, fontweight="bold", va="center", size=10)
        ax.text(24.8 + dx, 2.5, subtitle, ha="right", va="center", size=8)
        for i in range(3):
            x = 7 + dx + 6 * i
            ax.plot([x, x], [4.1, 20], color="#bbcfc5", linestyle="--", linewidth=.7)
            for j in range(5):
                y = 5 + 3 * j
                box(ax, x-2.6, y-.8, 1.5, 1.6, stock, fill, .1)
                box(ax, x+1.1, y-.8, 1.5, 1.6, stock, fill, .1)
            ax.text(x, 18.6, f"П{i+1}", size=7, ha="center", va="center")
        ax.plot([3+dx, 24+dx], [20,20], color="#9eb8ae", lw=.8)
    for x,y,w,h,label,fill in [(16,22.4,22,4.3,"Общий накопитель","#fff1d8"),
                                (16,28,22,4.2,"Упаковка","#f1ebf6"),
                                (41,28,12,4.2,"В отгрузку","#edf1e9")]:
        box(ax,x,y,w,h,fill,"#dbe7df")
        ax.text(x+w/2,y+h/2+0.6,label,ha="center",va="center",fontweight="bold",size=9)
    for zone, loc in [("ground",(7,8)),("high",(45,11))]:
        x, y = HUBS[zone]
        tint = GROUND if zone == "ground" else HIGH
        points = [(x,19.7),(loc[0],19.7),loc,(loc[0],20.2),(x,20.2)]
        a,b = zip(*points)
        ax.plot(a,b,ls=(0,(4,2)),linewidth=1.5,color=tint)
        ax.annotate("",xy=(x,y+.78),xytext=(x,20.2),arrowprops={"arrowstyle":"-|>","color":tint,"lw":1.5})
    ax.annotate("",xy=(27,28),xytext=(27,26.7),arrowprops={"arrowstyle":"-|>","color":"#66847a"})
    ax.annotate("",xy=(41,30.1),xytext=(38.2,30.1),arrowprops={"arrowstyle":"-|>","color":"#66847a"})
    save(fig,"01_floorplan")


def flow() -> None:
    fig, ax = plt.subplots(figsize=(9, 3.55))
    ax.set(xlim=(0, 12), ylim=(0, 6.3))
    ax.axis("off")
    nodes = {
        "input": (0.2, 2.65, 1.65, .95, "Заказы", "#eff4ee"),
        "wave": (2.1, 2.65, 1.6, .95, "Выпуск\nволны", "#deeee6"),
        "g": (4.45, 4.05, 2.1, 1.05, "Наземный отбор", "#dceee5"),
        "h": (4.45, 1.15, 2.1, 1.05, "Высотный отбор", "#deeaf5"),
        "join": (7.15, 2.65, 1.9, .95, "Вся волна\nв накопителе", "#e7efe8"),
        "pack": (9.6, 3.95, 1.9, .95, "Упаковка\nпо заказам", "#eee6f3"),
        "ship": (9.6, 1.35, 1.9, .95, "Отгрузка\nи отметка срока", "#e6efe8"),
    }
    for x,y,w,h,label,fill in nodes.values():
        box(ax,x,y,w,h,fill,"#c9dbd3")
        ax.text(x+w/2,y+h/2,label,ha="center",va="center",weight="bold",fontsize=8.5)
    for start,end in [((1.85,3.12),(2.1,3.12)),((3.7,3.12),(4.45,4.55)),((3.7,3.12),(4.45,1.67)),
                      ((6.55,4.55),(7.15,3.12)),((6.55,1.67),(7.15,3.12)),((9.05,3.12),(9.6,4.42)),
                      ((10.55,3.95),(10.55,2.30))]:
        ax.annotate("",xy=end,xytext=start,arrowprops={"arrowstyle":"-|>","color":"#63847a","lw":1.2})
    ax.text(2.9,2.2,"Лимит заказов\nили таймер",ha="center",va="top",fontsize=8)
    ax.text(5.5,.86,"Комплектовщик и подъёмник",ha="center",va="top",fontsize=8)
    ax.annotate("", xy=(5.5,2.25), xytext=(5.5,4.0),
                arrowprops={"arrowstyle":"<->","color":S["risk"],"lw":1.5,"ls":"--"})
    ax.text(5.65,3.15,"Перевод\nсотрудника",ha="left",va="center",fontsize=7.5,color="#9d522a")
    save(fig,"02_flow")


def resource_matrix(data) -> None:
    table = {(block["preset"], block["variant"]): block["policies"]["all_risk"]
             for block in data["blocks"]}
    variants = [key for key in STAFF_VARIANTS if key != "base"]
    labels = ["+ Комплектовщик", "+ Подъёмник", "+ Оба", "+ Упаковщик"]
    values = np.array([[100 * table[preset, variant]["vs_base"]["mean"] for variant in variants]
                       for preset in PRESETS])
    fig, ax = plt.subplots(figsize=(8.6, 3.7))
    cmap = LinearSegmentedColormap.from_list("warehouse_delta", ["#edbdad", "#f4f5ef", "#60b697"])
    matrix = ax.imshow(values, cmap=cmap, norm=TwoSlopeNorm(vmin=min(-5, values.min()),
                       vcenter=0, vmax=max(30, values.max())), aspect="auto")
    ax.set_xticks(range(len(labels)), labels=labels)
    ax.set_yticks(range(len(PRESETS)), labels=[row["label"] for row in PRESETS.values()])
    for i, row in enumerate(values):
        for j, value in enumerate(row):
            ax.text(j,i, f"{value:+.1f}".replace(".", ","), ha="center", va="center", fontweight="bold")
    ax.tick_params(axis="both", length=0, pad=7)
    fig.colorbar(matrix, ax=ax, label="Изменение, п.п.", shrink=.91)
    save(fig,"03_resources")


def policy_bars(data) -> None:
    base = [b for b in data["blocks"] if b["variant"] == "base"]
    schemes = ("#9eafba", "#8aa9d1", "#6b8bb4", "#6bb19c", "#287f6c")
    fig, ax = plt.subplots(figsize=(9, 3.4))
    center = np.arange(len(base))
    width = .15
    for i, (strategy, color) in enumerate(zip(STRATEGIES, schemes)):
        vals = [100 * b["policies"][strategy]["otd"]["mean"] for b in base]
        ax.bar(center + (i-2)*width, vals, width*.92, label=STRATEGY_LABELS[strategy], color=color)
    ax.set_xticks(center, ["Обычная", "Ярус 1", "Ярус 2", "Ярус 3", "Смена спроса", "Упаковка"])
    ax.set(ylim=(0,108),ylabel="Передано в срок, %")
    ax.grid(axis="y",color=GRID,linewidth=.7)
    ax.set_axisbelow(True)
    ax.legend(loc="upper center", bbox_to_anchor=(.5,-.10), ncol=3, frameon=False, fontsize=8)
    save(fig,"04_strategies")


def queues() -> None:
    cfg = staff_variant(load_config().updated(PRESETS["shift"]["config"]), "base")
    history = Simulation(cfg, generate_orders(cfg,4327), location_template(), "all_queue", True).run()["history"]
    hours = [8 + row["t"] / 3600 for row in history]
    fig, axes = plt.subplots(2,1,figsize=(8.6,3.7),sharex=True,layout="constrained")
    for ax, key, name, tint in zip(axes, ("ground","high"), ("Наземный отбор","Высотный отбор"),
                                   (GROUND,HIGH)):
        levels = [row[key] for row in history]
        ax.step(hours,levels,where="post",color=tint,linewidth=1.8)
        ax.fill_between(hours,levels,step="post",color=tint,alpha=.12)
        ax.axvline(8+cfg.arrivals_minutes*.45/60,color="#a36034",linestyle="--",linewidth=1.1)
        ax.text(.02,.82,name,transform=ax.transAxes,fontweight="bold")
        ax.set_ylabel("Маршруты")
        ax.grid(axis="y",color=GRID,linewidth=.65)
    axes[-1].set_xticks(range(8,17),[f"{i}:00" for i in range(8,17)])
    axes[-1].set_xlim(8,16)
    save(fig,"05_shift")


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    data = json.loads((ROOT / "results" / "experiments.json").read_text(encoding="utf-8"))
    floorplan()
    flow()
    resource_matrix(data)
    policy_bars(data)
    queues()


if __name__ == "__main__":
    main()

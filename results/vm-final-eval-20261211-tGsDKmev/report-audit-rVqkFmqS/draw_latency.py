"""Draw the report's common-axis version of the verified latency figure."""
import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter

study = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
plan = json.loads((study / "evaluation/plan.json").read_bytes())
rates = plan["configuration"]["rates"]
with (study / "evaluation/latency-distributions/latency-cdf-grid.csv").open() as source:
    grid = list(csv.DictReader(source))
styles = {
    "linux": ("#555555", ":"),
    "equal": ("#111111", "--"),
    "static": ("#0072B2", "-."),
    "cost": ("#008765", "-"),
    "frozen": ("#AB4587", (0, (5, 2))),
    "full": ("#CE4A00", "-"),
    "nice": ("#3599CA", (0, (1, 1))),
}
plt.rcParams.update({"font.size": 8.5, "pdf.fonttype": 42})
fig, axes = plt.subplots(1, 3, figsize=(7, 2.85), sharex=True, sharey=True)
for axis, regime in zip(axes, ("quiet", "contended", "queue_building"), strict=True):
    for mode, (color, style) in styles.items():
        data = [p for p in grid if p["regime"] == regime and p["mode"] == mode]
        times = [float(p["latency_ms"]) for p in data]
        shares = [float(p["mean_per_run_cdf"]) for p in data]
        assert len(times) == 300 and 5 < min(times) <= max(times) < 10_000
        assert shares == sorted(shares) and shares[-1] == 1
        # Outside the observed range the cumulative fractions are exactly zero and one.
        axis.plot([5, *times, 10_000], [0, *shares, 1], color=color, linestyle=style,
                  label=mode.capitalize(), linewidth=1.5 if mode == "full" else 1.05)
    axis.set_title(f"{rates[regime]} requests/s", fontsize=9.5, weight="medium")
    axis.set_xscale("log")
    axis.set_xlim(5, 10_000)
    axis.set_xticks([10, 100, 1000, 10000], labels=["10", "100", "1,000", "10,000"])
    axis.set_ylim(-0.015, 1.02)
    axis.set_yticks([0, .25, .5, .75, 1])
    axis.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    axis.minorticks_off()
    axis.set_axisbelow(True)
    axis.grid(True, color="#dddddd", linewidth=.6)
    axis.spines[["right", "top"]].set_visible(False)
    axis.tick_params(length=2)
axes[0].set_ylabel("Requests completed")
fig.text(.53, .18, "Time since scheduled arrival (ms, logarithmic scale)", ha="center")
handles, names = axes[0].get_legend_handles_labels()
fig.legend(handles, names, loc="lower center", ncol=7, frameon=False,
           columnspacing=1.15, handlelength=2.3, handletextpad=.45)
fig.subplots_adjust(left=.10, right=.965, top=.87, bottom=.32, wspace=.23)
fig.savefig(args.output, metadata={"CreationDate": None, "ModDate": None})

"""Format the final report tables from the reconciled study and whole-run diagnostics."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import mean


STUDY = Path(__file__).resolve().parent
EVAL = STUDY / "evaluation"
LOADS = ("quiet", "contended", "queue_building")
CONTRASTS = (
    ("H1", "Cost vs. static"),
    ("H2_cost", "Full vs. cost"),
    ("H2_frozen", "Full vs. frozen"),
    ("mechanism", "Equal vs. Linux"),
    ("H3", "Full vs. nice"),
)


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def signed(value):
    number = f"{abs(value):,.1f}".replace(",", r"\,")
    sign = "+" if value > 0 else "-" if value < 0 else ""
    return sign + number


def row(values):
    return " & ".join(map(str, values)) + r" \\" + "\n"


def export(destination):
    verification = read(STUDY / "verification.json")
    analysis_file = EVAL / "analysis/analysis.json"
    analysis = read(analysis_file)
    diagnostics = read(EVAL / "diagnostics/diagnostics.json")
    diagnostic_inputs = read(EVAL / "diagnostics/input-hashes.json")
    groups_file = EVAL / "diagnostics/diagnostic-groups.csv"
    checkpoint = verification["campaigns"]["evaluation"]
    pairs = verification["pairs_per_comparison"]
    if (not verification["all_trial_checkpoints_reconciled"] or not analysis["complete"]
            or analysis["failures"] or analysis["issues"]
            or analysis["plan_sha256"] != checkpoint["plan_sha256"]
            or diagnostic_inputs["plan_sha256"] != checkpoint["plan_sha256"]
            or diagnostic_inputs["analysis_sha256"] != digest(analysis_file)
            or diagnostics["artifact_sha256"][groups_file.name] != digest(groups_file)
            or not checkpoint["verified_runs"] == analysis["usable_runs"] == diagnostics["included_runs"]
            or digest(EVAL / "analysis/paired-effects.csv") != analysis["artifact_sha256"]["paired-effects.csv"]):
        raise ValueError("The report needs a fully verified campaign with matching effects and diagnostics.")
    comparisons = {(r["hypothesis"], r["regime"]): r for r in analysis["comparisons"]}
    if len(comparisons) != len(LOADS) * len(CONTRASTS):
        raise ValueError("Incomplete primary comparisons")
    primary_table = []
    for hypothesis, label in CONTRASTS:
        cells = [label]
        for regime in LOADS:
            item = comparisons[hypothesis, regime]
            estimate = item["estimate"]
            if item["status"] != "complete" or estimate["n_pairs"] != pairs:
                raise ValueError(f"Incomplete comparison: {hypothesis}/{regime}")
            point, (lower, upper) = estimate["mean_difference"], estimate["ci95"]
            interval = rf"{signed(point)}\;[{signed(lower)},\,{signed(upper)}]"
            cells.append("$" + interval + "$")
        primary_table.append(row(cells))

    with groups_file.open(newline="") as stream:
        groups = {(r["regime"], r["metric"]): r for r in csv.DictReader(stream) if r["mode"] == "full"}

    def metric(regime, name, field="mean_of_runs"):
        record = groups[regime, name]
        if record["all_available"] != "True" or int(record["n_available_runs"]) != pairs:
            raise ValueError(f"Incomplete full-policy diagnostic: {regime}/{name}")
        return float(record[field])

    diagnostic_table = []
    for load in LOADS:
        runs = [r for r in analysis["run_metrics"] if r["regime"] == load and r["mode"] == "full"]
        if len(runs) != pairs or not all(r["usable"] for r in runs):
            raise ValueError(f"Missing full-policy runs: {load}")
        total_windows = int(metric(load, "transition_window_count", "total_windows"))
        if total_windows != pairs * (analysis["configuration"]["phases"] - 1):
            raise ValueError(f"Missing scored windows: {load}")
        missed = [int(metric(load, f"stage_{stage}_windows_without_stage_start", "total_windows")) for stage in "ac"]
        throughput = mean(r["throughput_per_s"] for r in runs)
        cpu_ms = sum(metric(load, f"stage_{stage}_cpu_us_per_completed_request") for stage in "abc") / 1000
        runnable = metric(load, "sampled_two_or_more_runnable_fraction") * 100
        diagnostic_table.append(row([analysis["configuration"]["rates"][load], f"{throughput:.2f}", f"{cpu_ms:.3f}",
                                     f"{runnable:.2f}", *(f"{count}/{total_windows}" for count in missed)]))

    destination.mkdir(parents=True, exist_ok=True)
    (destination / "paired-rows.tex").write_text("\\newcommand{\\pairedrows}{%\n" + "".join(primary_table) + "}\n")
    (destination / "diagnostic-rows.tex").write_text("\\newcommand{\\diagnosticrows}{%\n" + "".join(diagnostic_table) + "}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    export(parser.parse_args().output)

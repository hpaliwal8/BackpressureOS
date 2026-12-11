#!/usr/bin/env python3
"""Select frozen constants from a completed calibration campaign, without running work.

Usage: python3 scripts/select_calibration.py --plan CALIBRATION/plan.json \
           --output NEW-constants.json

Every planned run must pass, agree with the frozen specification, and retain
matching input hashes. Both the JSON and sibling Markdown output must be new.
Historical archived source hashes are checked against the plan; current binary
or driver versions do not invalidate an otherwise complete historical campaign.
No evaluation or pilot inputs are accepted. Ratios and ties use exact fractions
of integer transition-area totals, never rounded display metrics.
"""
import argparse
from collections import defaultdict
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import re
import sys

from workload_manifest import frozen_cohorts, frozen_windows_match

BINARY_PATHS = {"target/release/bpos-benchmark", "target/release/bpos-controller",
                "crates/bpos-loader/target/release/bpos-loader", "bpf/build/scx_bpos.bpf.o"}
SOURCE_PATHS = {"scripts/run_pipeline.py", "scripts/run_campaign.py",
                "scripts/prepare_campaign.py", "scripts/analyze_pipeline.py",
                "scripts/workload_manifest.py", "scripts/analyze_integration.py",
                "scripts/weight_step.py"}
SELECTION_RULE = ("For each family, minimize arithmetic mean of per-block per-regime primary area "
                  "divided by the same-block reference (static-0 or frozen-0); equal weight per "
                  "regime/block; tie by candidate index. No held-out inputs.")
LIMITATIONS = ("Small calibration sample and finite candidate sets; selections are not evidence of "
               "held-out performance benefit or global optimality. Regimes and blocks receive equal "
               "weight after normalization within each family. VM interference and fixed observation "
               "instrumentation remain. Kernel consumption is not independently recorded in the "
               "ordinary calibration runs; separate diagnostic integration receipts establish that gate.")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def positive_integer(value):
    return type(value) is int and value > 0


def fraction_json(value):
    return {"numerator": value.numerator, "denominator": value.denominator,
            "value": float(value)}


class Inputs:
    def __init__(self, root):
        self.root = root.resolve()
        self.hashes = {}

    def path(self, relative):
        path = (self.root / relative).resolve()
        require(path.is_relative_to(self.root), f"input escapes calibration directory: {relative}")
        return path

    def read(self, relative):
        path = self.path(relative)
        content = path.read_bytes()
        key = str(path.relative_to(self.root))
        digest = hashlib.sha256(content).hexdigest()
        require(key not in self.hashes or self.hashes[key] == digest, f"input changed while reading: {key}")
        self.hashes[key] = digest
        return content

    def digest(self, relative):
        self.read(relative)
        return self.hashes[str(self.path(relative).relative_to(self.root))]

    def json(self, relative):
        def nonfinite(value):
            raise ValueError(f"nonfinite JSON value in {relative}: {value}")
        return json.loads(self.read(relative), parse_constant=nonfinite)

    def unchanged(self):
        for name, expected in self.hashes.items():
            require(hashlib.sha256(self.path(name).read_bytes()).hexdigest() == expected,
                    f"input changed during selection: {name}")


def checked_primary(analysis, spec, configuration):
    label = spec["id"]
    require(analysis.get("schema") == "bpos-pipeline-analysis-v1"
            and analysis.get("status") == "complete" and analysis.get("valid_trace") is True
            and analysis.get("drained") is True and analysis.get("issues") == [],
            f"{label}: workload analysis is not complete and valid")
    require(analysis.get("window_ns") == configuration["window_ns"], f"{label}: metric window differs")
    coverage = analysis["coverage"]
    count = coverage["expected_requests"]
    require(positive_integer(count) and coverage["arrival_records"] == count
            and coverage["completion_records"] == count and coverage["missing_arrival_ids"] == []
            and coverage["missing_completion_ids"] == [], f"{label}: incomplete request coverage")
    primary = analysis["primary"]
    require(isinstance(primary, dict), f"{label}: missing primary metric")
    transitions = primary["transitions"]
    transition_count = primary["transition_count"]
    require(positive_integer(transition_count) and len(transitions) == transition_count
            and transition_count == configuration["phases"] - 1
            and primary.get("windows_overlap") is False, f"{label}: invalid transition coverage")
    total = primary["sum_transition_area_request_ns"]
    require(type(total) is int and total >= 0
            and all(type(t["area_request_ns"]) is int and t["area_request_ns"] >= 0
                    and t["end_ns"] - t["start_ns"] == configuration["window_ns"] for t in transitions)
            and total == sum(t["area_request_ns"] for t in transitions), f"{label}: inconsistent primary area")
    value = Fraction(total, transition_count * 1_000_000)
    display = primary["mean_transition_area_request_ms"]
    require(type(display) in (int, float) and math.isfinite(display)
            and math.isclose(display, float(value), rel_tol=1e-12, abs_tol=1e-9),
            f"{label}: primary display does not match integer area")
    secondary = analysis["secondary"]
    require(secondary["full_area_request_ns"] == secondary["sum_latency_ns"],
            f"{label}: full-drain identity differs")
    return value


def select(plan_path):
    """Return JSON data and explanatory Markdown; does not write any file."""
    plan_path = Path(plan_path).resolve()
    inputs = Inputs(plan_path.parent)
    plan = inputs.json(plan_path.name)
    plan_hash = inputs.digest(plan_path.name)
    frozen = inputs.read("plan.sha256").decode("ascii").split()
    require(len(frozen) == 2 and frozen[0] == plan_hash and frozen[1] == plan_path.name,
            "plan does not match its frozen SHA-256 receipt")
    require(plan.get("schema") == "bpos-campaign-v1" and plan.get("role") == "calibration"
            and plan.get("frozen_before_execution") is True, "only frozen calibration plans are accepted")
    require(plan.get("selection_rule") == SELECTION_RULE, "unsupported or changed frozen selection rule")
    expected_binaries = plan["binary_sha256"]
    expected_sources = plan["runner_source_sha256"]
    require(set(expected_binaries) == BINARY_PATHS, "plan must freeze all four binaries")
    require(SOURCE_PATHS <= expected_sources.keys(), "plan omits a required runner or analysis source hash")
    require(all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in
                [*expected_binaries.values(), *expected_sources.values()]), "invalid frozen hash")
    configuration = plan["configuration"]
    require(positive_integer(configuration["blocks"]) and positive_integer(configuration["phases"])
            and configuration["phases"] >= 2 and configuration["window_ns"] == 1_500_000_000,
            "invalid calibration block/phase/window configuration")
    regimes = list(configuration["rates"])
    require(bool(regimes), "calibration has no regimes")
    expected_cells = {(block, regime) for block in range(1, configuration["blocks"] + 1) for regime in regimes}
    specs = plan["runs"]
    ids = [spec["id"] for spec in specs]
    require(ids and len(ids) == len(set(ids)) and all(re.fullmatch(r"[A-Za-z0-9_-]+", name) for name in ids),
            "planned run IDs must be nonempty, safe and unique")
    status = inputs.json("campaign-status.json")
    require(status.get("complete") is True and status.get("plan_sha256") == plan_hash,
            "campaign has not completed against this frozen plan")
    records = status["records"]
    require([record["id"] for record in records] == ids and all(record.get("passed") is True for record in records),
            "campaign completion receipt does not cover every planned run in order")
    records = {record["id"]: record for record in records}
    metrics = {"static": defaultdict(dict), "frozen": defaultdict(dict)}
    constants = {"static": {}, "frozen": {}}
    cells = {}
    summaries = []
    integration_limitations = set()
    for spec in specs:
        name = spec["id"]
        family = spec["mode"]
        match = re.fullmatch(r"(static|frozen)-(0|[1-9][0-9]*)", spec["label"])
        require(match is not None and family == match.group(1), f"{name}: unknown calibration family/candidate")
        index = int(match.group(2))
        cell = (spec["block"], spec["regime"])
        require(cell in expected_cells and cell not in metrics[family][index], f"{name}: unexpected or duplicate calibration cell")
        setting = spec[family]
        require(isinstance(setting, str) and (index not in constants[family] or constants[family][index] == setting),
                f"{name}: candidate changes between blocks/regimes")
        constants[family][index] = setting
        manifest_hash = inputs.digest(spec["manifest"])
        require(manifest_hash == spec["manifest_sha256"], f"{name}: manifest differs from frozen plan")
        require(cell not in cells or cells[cell] == manifest_hash, f"{name}: paired candidates use different manifests")
        cells[cell] = manifest_hash
        metadata_path = str(Path(spec["manifest"]).with_suffix(".json"))
        manifest_meta = inputs.json(metadata_path)
        require(manifest_meta.get("sha256") == manifest_hash
                and manifest_meta.get("config", {}).get("role") == "calibration"
                and manifest_meta["config"].get("block") == cell[0]
                and manifest_meta["config"].get("regime") == cell[1], f"{name}: non-calibration or mismatched manifest metadata")
        base = Path("runs") / name
        receipt = inputs.json(base / "verification.json")
        integration = inputs.json(base / "integration.json")
        analysis = inputs.json(base / "analysis.json")
        require(inputs.digest(base / "verification.json") == records[name]["receipt_sha256"]
                and inputs.digest(base / "integration.json") == records[name]["integration_sha256"],
                f"{name}: final receipts changed after campaign completion")
        require(receipt.get("passed") is True and receipt.get("cleanup_passed") is True
                and receipt.get("error") is None and receipt.get("mode") == family,
                f"{name}: run failed or mode differs")
        require(integration.get("schema") == "bpos-integration-analysis-v1"
                and integration.get("passed") is True and integration.get("issues") == []
                and integration.get("mode") == family, f"{name}: integration failed or mode differs")
        require(not spec["diagnostics"] or integration.get("full_integration_verified") is True,
                f"{name}: requested diagnostic integration gate did not pass")
        required = {key: configuration[key] for key in ("capacity", "worker_cpu", "control_cpu", "timeout")}
        required.update({key: spec[key] for key in ("mode", "static", "frozen", "diagnostics")})
        actual = receipt["configuration"]
        require(all(actual.get(key) == value for key, value in required.items())
                and not actual.get("profile_bpf", False) and actual.get("kill_controller_after_ms") in (None, 0),
                f"{name}: runtime configuration differs from planned ordinary calibration")
        require(receipt.get("manifest_sha256") == manifest_hash
                and integration.get("manifest_sha256") == manifest_hash
                and inputs.digest(base / "manifest.csv") == manifest_hash, f"{name}: run manifest differs")
        require(inputs.digest(base / "manifest.json") == inputs.digest(metadata_path),
                f"{name}: run manifest metadata differs")
        require(inputs.json(base / "binary-sha256.json") == expected_binaries, f"{name}: run binaries differ")
        archived_sources = inputs.json(base / "source-sha256.json")
        require(all(archived_sources.get(path) == digest for path, digest in expected_sources.items()),
                f"{name}: archived runner sources differ from frozen plan")
        for path, digest in integration["input_sha256"].items():
            require(inputs.digest(base / path) == digest, f"{name}: changed integration input {path}")
        expected_analysis_inputs = {"manifest": "manifest.csv", "arrivals": "requests.arrivals.csv",
                                    "completions": "requests.completions.csv"}
        require(set(analysis["input_sha256"]) == set(expected_analysis_inputs), f"{name}: incomplete analysis input hashes")
        for key, filename in expected_analysis_inputs.items():
            require(inputs.digest(base / filename) == analysis["input_sha256"][key], f"{name}: changed metric input {filename}")
        require(integration["completion"] == analysis, f"{name}: saved and integration completion analyses differ")
        value = checked_primary(analysis, spec, configuration)
        cohorts = frozen_cohorts(inputs.path(spec["manifest"]), configuration, spec["regime"])
        require(frozen_windows_match(cohorts, analysis), f"{name}: transition windows differ from the frozen workload")
        require(analysis["coverage"]["expected_requests"] == manifest_meta["request_count"],
                f"{name}: expected request count differs from manifest metadata")
        metrics[family][index][cell] = value
        summaries.append({"id": name, "family": family, "candidate_index": index,
                          "block": cell[0], "regime": cell[1],
                          "primary_area_request_ms_exact": fraction_json(value)})
        integration_limitations.update(integration.get("limitations", []))
    selected = {}
    scores = {}
    for family in ("static", "frozen"):
        candidates = metrics[family]
        require(bool(candidates) and set(candidates) == set(range(len(candidates))),
                f"{family}: candidate indices must be contiguous from reference index zero")
        require(all(set(values) == expected_cells for values in candidates.values()),
                f"{family}: a candidate lacks a planned block/regime pair")
        reference = candidates[0]
        require(all(value > 0 for value in reference.values()), f"{family}: zero reference primary makes ratio undefined")
        means = {}
        scores[family] = []
        for index, values in sorted(candidates.items()):
            ratios = {cell: values[cell] / reference[cell] for cell in sorted(expected_cells)}
            means[index] = sum(ratios.values(), Fraction()) / len(ratios)
            scores[family].append({"candidate_index": index, "label": f"{family}-{index}",
                                   "constant": constants[family][index],
                                   "mean_reference_ratio": fraction_json(means[index]),
                                   "paired_cell_count": len(ratios),
                                   "ratios": [{"block": cell[0], "regime": cell[1],
                                               "reference_ratio": fraction_json(ratio)} for cell, ratio in ratios.items()]})
        selected[family] = min(means, key=lambda index: (means[index], index))
        for candidate in scores[family]:
            candidate["selected"] = candidate["candidate_index"] == selected[family]
    inputs.unchanged()
    result = {"schema": "bpos-calibration-selection-v1", "calibration_verified": True,
              "static": constants["static"][selected["static"]],
              "frozen": constants["frozen"][selected["frozen"]],
              "selection_rule": SELECTION_RULE, "selection_scores": scores,
              "calibration_plan": str(plan_path), "calibration_plan_sha256": plan_hash,
              "block_count": configuration["blocks"], "regimes": regimes, "planned_run_count": len(specs),
              "binary_sha256": expected_binaries, "runner_source_sha256": expected_sources,
              "run_primary_metrics": summaries, "inputs_root": str(inputs.root),
              "inputs_sha256": dict(sorted(inputs.hashes.items())),
              "selector_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "integration_limitations": sorted(integration_limitations), "limitations": LIMITATIONS}
    lines = ["# Frozen calibration selection", "",
             f"Selected static weights `{result['static']}` and frozen multipliers `{result['frozen']}`.", "",
             f"All {len(specs)} planned calibration runs passed their preserved run and integration checks,",
             f"covering {configuration['blocks']} blocks and {len(regimes)} regimes. The plan hash is `{plan_hash}`.", "",
             SELECTION_RULE, "", "The table reports the arithmetic mean of within-block/regime ratios.",
             "Lower is preferred. Exact integer-derived fractions determine ordering and ties; displayed",
             "decimals are descriptive. Static and frozen families use their own index-zero reference.", "",
             "| Family | Candidate | Constant | Mean reference ratio | Selected |",
             "|---|---:|---|---:|---|"]
    for family in ("static", "frozen"):
        for candidate in scores[family]:
            ratio = candidate["mean_reference_ratio"]["value"]
            lines.append(f"| {family} | {candidate['candidate_index']} | `{candidate['constant']}` | {ratio:.9f} | {'yes' if candidate['selected'] else ''} |")
    lines += ["", "Every run matched its planned constants, manifest, binary hashes and archived runner",
              "source hashes. Analysis and integration input hashes were rechecked against preserved raw",
              "files. No current executable was run and no pilot or held-out input was admitted.", "",
              LIMITATIONS, "", "The sibling JSON preserves exact scores, per-cell ratios, individual run metrics,",
              "all checked input hashes and recorded integration limitations.", ""]
    return result, "\n".join(lines)


def write_selection(output, result, markdown):
    output = Path(output)
    require(output.suffix.lower() == ".json", "output must end in .json")
    report = output.with_suffix(".md")
    require(not output.exists() and not report.exists(), "refusing to replace an existing JSON or Markdown artifact")
    data = json.dumps(result, indent=2, allow_nan=False) + "\n"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as json_stream, report.open("x") as markdown_stream:
        json_stream.write(data)
        markdown_stream.write(markdown)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result, markdown = select(args.plan)
        write_selection(args.output, result, markdown)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.exit(2, f"select_calibration: {error}\n")
    print(json.dumps({"calibration_verified": True, "static": result["static"], "frozen": result["frozen"],
                      "runs": result["planned_run_count"], "output": str(args.output)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

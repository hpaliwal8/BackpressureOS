#!/usr/bin/env python3
"""Validate fixed-work replay and analyze complete pipeline traces.

Manifest: id,phase,offset_ns,iterations_a,iterations_b,iterations_c
Arrivals: id,phase,intended_ns,iterations_a,iterations_b,iterations_c
Completions: id,finished_ns (order is irrelevant; IDs must be unique).

Incomplete or invalid runs keep primary and secondary performance fields null.
An observation endpoint supplies coverage diagnostics, not invented completion
times or completed-only performance estimates. All area arithmetic is integer
request*ns until conversion to display units.
"""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path

from workload_manifest import ITERATIONS, SCHEMA, load_manifest, read_integer_csv

ARRIVAL_FIELDS = ["id", "phase", "intended_ns", *ITERATIONS]
COMPLETION_FIELDS = ["id", "finished_ns"]
DEFAULT_WINDOW_NS = 1_500_000_000


def clipped_area_ns(lifetimes, start_ns, end_ns):
    """Direct per-request clipping, including carry-in and carry-out."""
    if end_ns < start_ns:
        raise ValueError("window ends before it starts")
    return sum(max(0, min(end, end_ns) - max(start, start_ns)) for start, end in lifetimes)


def sweep_area_ns(lifetimes, start_ns, end_ns):
    """Independent event integration used to check direct clipping exactly."""
    if end_ns < start_ns:
        raise ValueError("window ends before it starts")
    active = sum(start <= start_ns < end for start, end in lifetimes)
    events = Counter()
    for start, end in lifetimes:
        if start_ns < start < end_ns:
            events[start] += 1
        if start_ns < end < end_ns:
            events[end] -= 1
    area = 0
    previous = start_ns
    for timestamp, change in sorted(events.items()):
        area += active * (timestamp - previous)
        active += change
        previous = timestamp
    return area + active * (end_ns - previous)


def percentile(values, fraction):
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def analyze(manifest_path, arrivals_path, completions_path, window_ns=DEFAULT_WINDOW_NS,
            observation_end_ns=None, expected_manifest_sha256=None):
    result = {"schema": "bpos-pipeline-analysis-v1", "status": "invalid",
              "valid_trace": False, "drained": False, "issues": [],
              "primary": None, "secondary": None, "coverage": {},
              "window_ns": window_ns}

    def issue(code, detail):
        result["issues"].append({"code": code, "detail": detail})

    if not isinstance(window_ns, int) or window_ns <= 0:
        issue("invalid_window", "window_ns must be a positive integer")
        return result
    if observation_end_ns is not None and (not isinstance(observation_end_ns, int) or observation_end_ns < 0):
        issue("invalid_observation_endpoint", "observation_end_ns must be a nonnegative integer")
        return result
    paths = {"manifest": Path(manifest_path), "arrivals": Path(arrivals_path),
             "completions": Path(completions_path)}
    try:
        manifest = load_manifest(paths["manifest"])
        arrivals = read_integer_csv(paths["arrivals"], ARRIVAL_FIELDS)
        completions = read_integer_csv(paths["completions"], COMPLETION_FIELDS)
        result["input_sha256"] = {key: hashlib.sha256(path.read_bytes()).hexdigest() for key, path in paths.items()}
    except (OSError, ValueError, csv.Error) as exc:
        issue("input_error", str(exc))
        return result
    actual_hash = result["input_sha256"]["manifest"]
    if expected_manifest_sha256 is not None and actual_hash != expected_manifest_sha256:
        issue("manifest_hash_mismatch", {"expected": expected_manifest_sha256, "actual": actual_hash})
    metadata_path = paths["manifest"].with_suffix(".json")
    if metadata_path.exists():
        try:
            metadata = json.loads(metadata_path.read_text())
            if metadata.get("schema") != SCHEMA or metadata.get("sha256") != actual_hash or metadata.get("request_count") != len(manifest):
                issue("manifest_metadata_mismatch", "sibling metadata does not describe the manifest")
        except (OSError, ValueError, AttributeError) as exc:
            issue("manifest_metadata_error", str(exc))
    expected_ids = set(range(len(manifest)))
    arrival_counts = Counter(row["id"] for row in arrivals)
    completion_counts = Counter(row["id"] for row in completions)
    missing_arrivals = sorted(expected_ids - arrival_counts.keys())
    missing_completions = sorted(expected_ids - completion_counts.keys())
    coverage = {"expected_requests": len(manifest), "arrival_records": len(arrivals),
                "completion_records": len(completions),
                "missing_arrival_ids": missing_arrivals,
                "missing_completion_ids": missing_completions}
    result["coverage"] = coverage
    for label, counts in [("arrival", arrival_counts), ("completion", completion_counts)]:
        duplicate = sorted(key for key, count in counts.items() if count != 1)
        unknown = sorted(counts.keys() - expected_ids)
        if duplicate:
            issue(f"duplicate_{label}_ids", duplicate)
        if unknown:
            issue(f"unknown_{label}_ids", unknown)
    if missing_arrivals:
        issue("missing_arrival_ids", missing_arrivals)
    if [row["id"] for row in arrivals] != list(range(len(manifest))):
        issue("arrival_order_or_coverage", "arrivals must retain the complete ordered manifest")
    by_arrival = {row["id"]: row for row in arrivals}
    by_completion = {row["id"]: row for row in completions}
    start_ns = None
    for row in arrivals:
        if row["id"] not in expected_ids:
            continue
        original = manifest[row["id"]]
        if any(row[key] != original[key] for key in ("phase", *ITERATIONS)):
            issue("workload_row_mismatch", row["id"])
        origin = row["intended_ns"] - original["offset_ns"]
        if origin < 0:
            issue("negative_replay_origin", row["id"])
        if start_ns is None:
            start_ns = origin
        elif origin != start_ns:
            issue("arrival_schedule_mismatch", row["id"])
    result["replay_start_ns"] = start_ns
    for row in completions:
        arrival = by_arrival.get(row["id"])
        if row["finished_ns"] == 0 or arrival and row["finished_ns"] < arrival["intended_ns"]:
            issue("invalid_completion_timestamp", row["id"])
        if observation_end_ns is not None and row["finished_ns"] > observation_end_ns:
            issue("completion_after_observation_endpoint", row["id"])
    if result["issues"]:
        return result
    result["valid_trace"] = True
    if missing_completions:
        result["status"] = "incomplete"
        issue("incomplete_run", "some scheduled requests lack completion records; no completed-only performance summary is reported")
        if observation_end_ns is not None:
            eligible = {row["id"] for row in arrivals if row["intended_ns"] <= observation_end_ns}
            coverage["observation_end_ns"] = observation_end_ns
            coverage["scheduled_by_endpoint"] = len(eligible)
            coverage["known_completed_by_endpoint"] = len(completions)
            coverage["unmatched_ids_scheduled_by_endpoint"] = sorted(eligible - completion_counts.keys())
            coverage["not_yet_scheduled_at_endpoint"] = len(expected_ids - eligible)
        return result
    result["drained"] = True
    result["status"] = "complete"
    lifetimes = [(row["intended_ns"], by_completion[row["id"]]["finished_ns"]) for row in arrivals]
    first = min(start for start, _ in lifetimes)
    last = max(end for _, end in lifetimes)
    sum_latency_ns = sum(end - start for start, end in lifetimes)
    full_area_ns = sweep_area_ns(lifetimes, first, last)
    if full_area_ns != sum_latency_ns:
        issue("full_drain_identity_failed", {"swept_area_ns": full_area_ns, "sum_latency_ns": sum_latency_ns})
    transitions = []
    for previous, row in zip(arrivals, arrivals[1:]):
        if row["phase"] == previous["phase"]:
            continue
        begin = row["intended_ns"]
        direct = clipped_area_ns(lifetimes, begin, begin + window_ns)
        swept = sweep_area_ns(lifetimes, begin, begin + window_ns)
        if direct != swept:
            issue("window_identity_failed", {"phase": row["phase"], "clipped_ns": direct, "swept_ns": swept})
        transitions.append({"phase": row["phase"], "arrival_id": row["id"],
                            "start_ns": begin, "end_ns": begin + window_ns,
                            "area_request_ns": direct, "area_request_ms": direct / 1_000_000})
    if result["issues"]:
        result.update(status="invalid", valid_trace=False, drained=False)
        return result
    if transitions:
        total = sum(row["area_request_ns"] for row in transitions)
        result["primary"] = {"transition_count": len(transitions),
                             "windows_overlap": any(b["start_ns"] < a["end_ns"] for a, b in zip(transitions, transitions[1:])),
                             "sum_transition_area_request_ns": total,
                             "mean_transition_area_request_ms": total / len(transitions) / 1_000_000,
                             "transitions": transitions}
    durations = [end - start for start, end in lifetimes]
    result["secondary"] = {"completed_requests": len(lifetimes),
                           "mean_latency_ms": sum_latency_ns / len(lifetimes) / 1_000_000,
                           "p95_latency_ms": percentile(durations, .95) / 1_000_000,
                           "p99_latency_ms": percentile(durations, .99) / 1_000_000,
                           "full_area_request_ns": full_area_ns,
                           "sum_latency_ns": sum_latency_ns,
                           "full_area_request_ms": full_area_ns / 1_000_000,
                           "drained_elapsed_ns": last - first,
                           "completed_throughput_per_s": len(lifetimes) * 1_000_000_000 / (last - first) if last > first else None}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--arrivals", type=Path, required=True)
    parser.add_argument("--completions", type=Path, required=True)
    parser.add_argument("--window-ns", type=int, default=DEFAULT_WINDOW_NS)
    parser.add_argument("--observation-end-ns", type=int)
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = analyze(args.manifest, args.arrivals, args.completions, args.window_ns,
                     args.observation_end_ns, args.manifest_sha256)
    text = json.dumps(result, indent=2) + "\n"
    if args.output:
        with args.output.open("x") as stream:
            stream.write(text)
    print(text, end="")
    return {"complete": 0, "incomplete": 1, "invalid": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())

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

from workload_manifest import DEFAULT_WINDOW_NS, ITERATIONS, SCHEMA, load_manifest, read_integer_csv

ARRIVAL_FIELDS = ["id", "phase", "intended_ns", *ITERATIONS]
COMPLETION_FIELDS = ["id", "finished_ns"]
ADMISSION_FIELDS = ["id", "attempted_ns", "admitted_ns"]
FINAL_FIELDS = ["id", "phase", "intended_ns", "finished_ns", "latency_ms", *ITERATIONS]


def verify_metric_input_hashes(directory, receipt, hashes, digest):
    """Check the archived files named by this version of the metric analysis."""
    names = {"manifest": "manifest.csv", "arrivals": "requests.arrivals.csv",
             "completions": "requests.completions.csv"}
    if receipt.get("measurement_revision", 1) >= 2 or "admissions" in hashes:
        names["admissions"] = "requests.admissions.csv"
    if receipt.get("measurement_revision", 1) >= 3:
        names.update(requests="requests.csv", observations="requests.observations.csv")
    if set(hashes) != names.keys():
        raise ValueError(f"{directory}: incorrect set of metric input hashes")
    for key, name in names.items():
        if digest(directory / name) != hashes[key]:
            raise ValueError(f"{directory}: changed metric input {name}")


def clipped_area_ns(lifetimes, start_ns, end_ns):
    """Direct per-request clipping, including carry-in and carry-out."""
    if end_ns < start_ns:
        raise ValueError("window ends before it starts")
    return sum(max(0, min(end, end_ns) - max(start, start_ns)) for start, end in lifetimes)


def sweep_occupancy_ns(lifetimes, start_ns, end_ns):
    """Return request-ns of backlog and ns with at least two unfinished requests."""
    if end_ns < start_ns:
        raise ValueError("window ends before it starts")
    active = sum(start <= start_ns < end for start, end in lifetimes)
    events = Counter()
    for start, end in lifetimes:
        if start_ns < start < end_ns:
            events[start] += 1
        if start_ns < end < end_ns:
            events[end] -= 1
    events[end_ns] += 0
    area = multiple = 0
    previous = start_ns
    for timestamp, change in sorted(events.items()):
        elapsed = timestamp - previous
        area += active * elapsed
        if active >= 2:
            multiple += elapsed
        active += change
        previous = timestamp
    return area, multiple


def sweep_area_ns(lifetimes, start_ns, end_ns):
    """Independent event integration used to check direct clipping exactly."""
    return sweep_occupancy_ns(lifetimes, start_ns, end_ns)[0]


def percentile(values, fraction):
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def admission_timing(rows, arrivals, completions, endpoint):
    """One serial producer attempts and admits a prefix, in manifest order."""
    lateness = []
    available_to_attempt = []
    waiting = []
    admitted_count = 0
    previous = 0
    for expected_id, row in enumerate(rows):
        request, attempt, admitted = (row[key] for key in ADMISSION_FIELDS)
        if request != expected_id or request not in arrivals:
            raise ValueError(f"unexpected admission ID {request}, expected {expected_id}")
        intended = arrivals[request]["intended_ns"]
        if attempt < max(previous, intended) or endpoint is not None and attempt > endpoint:
            raise ValueError(f"invalid attempt time for request {request}")
        lateness.append(attempt - intended)
        available_to_attempt.append(attempt - max(previous, intended))
        if admitted is None:
            if request != len(rows)-1:
                raise ValueError(f"new attempt after failed admission of {request}")
            break
        if admitted < attempt or endpoint is not None and admitted > endpoint:
            raise ValueError(f"invalid admission time for request {request}")
        if request in completions and completions[request]["finished_ns"] < admitted:
            raise ValueError(f"completion precedes admission for request {request}")
        waiting.append(admitted - attempt)
        admitted_count += 1
        previous = admitted
    if any(request >= admitted_count for request in completions):
        raise ValueError("completed request lacks successful admission")

    def delay_summary(delays):
        return ({"p50": percentile(delays, .5), "p95": percentile(delays, .95), "max": max(delays)}
                if delays else None)

    return {"attempted_requests": len(rows), "admitted_requests": admitted_count,
            "intended_to_attempt_ns": delay_summary(lateness),
            "producer_available_to_attempt_ns": delay_summary(available_to_attempt),
            "attempt_to_admission_ns": delay_summary(waiting)}


class MissingTerminalObservation(ValueError):
    """A drained benchmark has no complete terminal observation."""


def check_completion_evidence(final_path, observations_path, arrivals, completions):
    """The serial stage C records the finish of FIFO request count - 1."""
    previous = 0
    count = 0
    with final_path.open(newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        if reader.fieldnames != FINAL_FIELDS:
            raise ValueError("unexpected final request table header")
        for index, row in enumerate(reader):
            if (None in row or None in row.values() or index not in arrivals or
                    any(row[k] != str(v) for k, v in arrivals[index].items())):
                raise ValueError(f"final request identity or work differs at row {index}")
            finish = completions[index]["finished_ns"]
            if row["finished_ns"] != str(finish) or finish < previous:
                raise ValueError(f"final completion or FIFO order differs at request {index}")
            if float(row["latency_ms"]) != (finish - arrivals[index]["intended_ns"]) / 1e6:
                raise ValueError(f"final latency differs at request {index}")
            previous = finish
            count += 1
    if count != len(arrivals):
        raise ValueError("final table does not cover all requests")
    terminal_stages = set()
    terminal_time = None
    with observations_path.open(newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        for row in reader:
            stage, completed, last, done = (int(row[k]) for k in ("stage", "count", "last_sample_ns", "done"))
            if stage not in (0, 1, 2) or done not in (0, 1):
                raise ValueError("invalid stage or done flag in observations")
            if stage == 2:
                if not 0 <= completed <= count:
                    raise ValueError(f"stage C count {completed} outside the manifest")
                expected_last = completions[completed - 1]["finished_ns"] if completed else 0
                if last != expected_last:
                    raise ValueError(f"stage C counter {completed} disagrees with completion journal")
            if done:
                timestamp = int(row["time_ns"])
                if timestamp != terminal_time:
                    if terminal_time is not None and terminal_stages != {0, 1, 2}:
                        raise ValueError("incomplete terminal observation frame")
                    terminal_time = timestamp
                    terminal_stages.clear()
                if completed != count or stage in terminal_stages:
                    raise ValueError(f"terminal stage {stage} count disagrees with drain")
                terminal_stages.add(stage)
            elif terminal_time is not None:
                raise ValueError("observation after terminal state")
    if terminal_stages != {0, 1, 2}:
        raise MissingTerminalObservation("missing terminal observation for a drained stage")


def analyze(manifest_path, arrivals_path, completions_path, window_ns=DEFAULT_WINDOW_NS,
            observation_end_ns=None, expected_manifest_sha256=None, require_admissions=False,
            admissions_path=None, require_completion_evidence=False):
    result = {"schema": "bpos-pipeline-analysis-v1", "status": "invalid",
              "valid_trace": False, "drained": False, "issues": [],
              "primary": None, "secondary": None, "request_overlap": None, "coverage": {},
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
    # The benchmark derives sibling journal names from the chosen trace stem.
    arrival_path = paths["arrivals"]
    admission_name = (arrival_path.name[:-len("arrivals.csv")] + "admissions.csv"
                      if arrival_path.name.endswith("arrivals.csv")
                      else arrival_path.stem + ".admissions.csv")
    admission_path = Path(admissions_path) if admissions_path else arrival_path.with_name(admission_name)
    if admissions_path is not None or admission_path.exists() or require_admissions:
        try:
            records = read_integer_csv(admission_path, ADMISSION_FIELDS, nullable={"admitted_ns"})
            result["input_sha256"]["admissions"] = hashlib.sha256(admission_path.read_bytes()).hexdigest()
            if missing_completions and not records:
                # A killed producer can leave only the header before its post-run export.
                result["admission_timing"] = None
            else:
                result["admission_timing"] = admission_timing(records, by_arrival, by_completion, observation_end_ns)
        except (OSError, ValueError, csv.Error) as exc:
            issue("invalid_admission_journal", str(exc))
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
    benchmark_journal = arrival_path.name.endswith(".arrivals.csv")
    if not result["issues"] and not missing_completions and (benchmark_journal or require_completion_evidence):
        stem = arrival_path.name.removesuffix(".arrivals.csv") if benchmark_journal else "requests"
        final_path = arrival_path.with_name(stem + ".csv")
        observations_path = arrival_path.with_name(stem + ".observations.csv")
        try:
            check_completion_evidence(final_path, observations_path, by_arrival, by_completion)
            for key, path in (("requests", final_path), ("observations", observations_path)):
                result["input_sha256"][key] = hashlib.sha256(path.read_bytes()).hexdigest()
        except MissingTerminalObservation as exc:
            issue("missing_terminal_completion_observation", str(exc))
        except (OSError, KeyError, TypeError, ValueError, csv.Error) as exc:
            issue("invalid_completion_evidence", str(exc))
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
    full_area_ns, multiple_ns = sweep_occupancy_ns(lifetimes, first, last)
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
    result["request_overlap"] = {"interval_ns": [first, last], "two_or_more_unfinished_ns": multiple_ns,
                                 "two_or_more_unfinished_fraction": multiple_ns / (last-first) if last > first else None}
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
    parser.add_argument("--admissions", type=Path, help="admission journal, defaults to the benchmark sibling if present")
    parser.add_argument("--require-completion-evidence", action="store_true",
                        help="also require requests.csv and requests.observations.csv for generic journal names")
    parser.add_argument("--window-ns", type=int, default=DEFAULT_WINDOW_NS)
    parser.add_argument("--observation-end-ns", type=int)
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = analyze(args.manifest, args.arrivals, args.completions, args.window_ns,
                     args.observation_end_ns, args.manifest_sha256, admissions_path=args.admissions,
                     require_completion_evidence=args.require_completion_evidence)
    text = json.dumps(result, indent=2) + "\n"
    if args.output:
        with args.output.open("x") as stream:
            stream.write(text)
    print(text, end="")
    return {"complete": 0, "incomplete": 1, "invalid": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())

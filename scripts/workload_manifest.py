#!/usr/bin/env python3
"""Create deterministic, immutable fixed-work pipeline input (standard library only).

The CSV is the replay contract; the sibling JSON records its SHA-256 and the
generation settings. Neither output is overwritten. First arrivals in each
phase stay exactly on the phase boundary even when within-phase jitter is used.
"""
import argparse
import csv
from fractions import Fraction
import hashlib
import io
import json
import math
from pathlib import Path
import random
import re

SCHEMA = "bpos-workload-v1"
FIELDS = ["id", "phase", "offset_ns", "iterations_a", "iterations_b", "iterations_c"]
ITERATIONS = FIELDS[3:]
NS = 1_000_000_000
DEFAULT_WINDOW_NS = 1_500_000_000
U64_MAX = (1 << 64) - 1
MAX_STAGE_ITERATIONS = 500_000_000
COSTS = [(2, 3, 4), (4, 2, 3), (3, 4, 2)]
FULL_ROTATION_PHASES = 1 + len(COSTS)  # The first cohort has no scored transition.
MAX_OPS_PER_MS = MAX_STAGE_ITERATIONS // max(map(max, COSTS))


def scored_bottleneck_changes(phases):
    stages = ["ABC"[cost.index(max(cost))] for cost in COSTS]
    return [f"{stages[(i-1) % len(stages)]}->{stages[i % len(stages)]}" for i in range(1, phases)]


def read_integer_csv(path, fields, *, nullable=()):
    """Reject ambiguous schemas, malformed/truncated rows, and non-u64 values."""
    with Path(path).open(newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != list(fields):
            raise ValueError(f"{path}: expected CSV header {','.join(fields)}")
        rows = []
        for line, values in enumerate(reader, 2):
            if len(values) != len(fields):
                raise ValueError(f"{path}:{line}: expected {len(fields)} columns")
            row = {}
            for field, value in zip(fields, values):
                if value == "" and field in nullable:
                    row[field] = None
                elif re.fullmatch(r"[0-9]+", value) is None:
                    raise ValueError(f"{path}:{line}: fields must be unsigned decimal integers")
                else:
                    row[field] = int(value)
                    if row[field] > U64_MAX:
                        raise ValueError(f"{path}:{line}: integer exceeds u64")
            rows.append(row)
    return rows


def validate_manifest(rows):
    if not rows:
        raise ValueError("manifest has no requests")
    total = None
    previous_offset = -1
    previous_phase = 0
    for expected_id, row in enumerate(rows):
        if row["id"] != expected_id:
            raise ValueError("manifest IDs must be unique, contiguous, and ordered from zero")
        if row["offset_ns"] <= previous_offset:
            raise ValueError("manifest offsets must strictly increase")
        if row["phase"] not in (previous_phase, previous_phase + 1) or (expected_id == 0 and row["phase"] != 0):
            raise ValueError("manifest phases must start at zero and advance one at a time")
        iterations = [row[key] for key in ITERATIONS]
        if any(not 1 <= count <= MAX_STAGE_ITERATIONS for count in iterations):
            raise ValueError(f"every stage operation count must be in 1..{MAX_STAGE_ITERATIONS}")
        if total is None:
            total = sum(iterations)
        if sum(iterations) != total:
            raise ValueError("all requests must have equal total operation counts")
        previous_offset, previous_phase = row["offset_ns"], row["phase"]
    return rows


def load_manifest(path):
    return validate_manifest(read_integer_csv(path, FIELDS))


def frozen_cohorts(path, config, regime):
    """Compare the replay bytes with the declared workload, including allowed jitter."""
    rows = load_manifest(path)
    try:
        rate = Fraction(str(config['rates'][regime]))
        duration = Fraction(str(config['phase_seconds']))
        jitter = Fraction(str(config['jitter_fraction']))
        phases, unit = config['phases'], config['ops_per_ms']
    except (KeyError, ValueError, TypeError, ZeroDivisionError) as error:
        raise ValueError('incomplete or invalid frozen workload configuration') from error
    phase_ns = duration * NS
    if (not 0 < rate <= NS or phase_ns <= 0 or phase_ns.denominator != 1
            or not 0 <= jitter <= Fraction(45, 100) or type(phases) is not int or phases < 2
            or type(unit) is not int or not 1 <= unit <= MAX_OPS_PER_MS):
        raise ValueError('invalid frozen workload dimensions')
    if config.get('require_full_bottleneck_rotation') and phases < FULL_ROTATION_PHASES:
        raise ValueError('frozen workload omits a scored bottleneck change')
    count = math.ceil(rate * duration)
    if len(rows) != phases * count:
        raise ValueError(f'frozen workload requires {phases} cohorts of {count} requests')
    if config.get('window_ns') != DEFAULT_WINDOW_NS or (phases > 2 and phase_ns < DEFAULT_WINDOW_NS):
        raise ValueError('frozen workload requires nonoverlapping 1.5-second transition windows')
    period = NS / rate
    jitter_ns = int(period * jitter)
    phase_ns = int(phase_ns)
    cohorts = []
    for i, row in enumerate(rows):
        phase, index = divmod(i, count)
        start = phase * phase_ns
        nominal = start + int(index * period)
        tolerance = jitter_ns if index else 0
        if (row['phase'] != phase or not start <= row['offset_ns'] < start + phase_ns
                or abs(row['offset_ns'] - nominal) > tolerance
                or any(row[key] != unit * cost for key, cost in zip(ITERATIONS, COSTS[phase % len(COSTS)]))):
            raise ValueError(f'request {i} differs from the frozen cohort, schedule or stage work')
        if not index:
            cohorts.append((phase, i, start))
    return cohorts


def frozen_windows_match(cohorts, completion):
    if not isinstance(completion, dict) or completion.get('status') != 'complete':
        return False
    primary = completion.get('primary')
    origin = completion.get('replay_start_ns')
    if (not isinstance(primary, dict) or type(origin) is not int
            or not isinstance(primary.get('transitions'),list)):
        return False
    expected = [(phase, first, origin + offset, origin + offset + DEFAULT_WINDOW_NS)
                for phase, first, offset in cohorts[1:]]
    windows = primary['transitions']
    return (completion.get('window_ns') == DEFAULT_WINDOW_NS and primary.get('windows_overlap') is False
            and primary.get('transition_count') == len(windows) == len(expected)
            and all(isinstance(w,dict) and (w.get('phase'),w.get('arrival_id'),w.get('start_ns'),w.get('end_ns')) == bounds
                    for w,bounds in zip(windows,expected)))


def generate(ops_per_ms, rate="100", phase_seconds="5", phases=6, seed=0, jitter_fraction="0"):
    rate, duration, jitter = Fraction(str(rate)), Fraction(str(phase_seconds)), Fraction(str(jitter_fraction))
    if not isinstance(ops_per_ms, int) or not 1 <= ops_per_ms <= MAX_OPS_PER_MS:
        raise ValueError(f"ops-per-ms must be an integer in 1..{MAX_OPS_PER_MS}")
    if not isinstance(phases, int) or phases <= 0:
        raise ValueError("phases must be positive")
    if rate <= 0 or rate > NS or duration <= 0:
        raise ValueError("rate must be in (0, 1e9], and phase duration must be positive")
    if duration * NS != int(duration * NS):
        raise ValueError("phase duration must be an integer number of nanoseconds")
    if not 0 <= jitter <= Fraction(45, 100):
        raise ValueError("jitter-fraction must be between 0 and 0.45")
    phase_ns = int(duration * NS)
    if phase_ns * phases > U64_MAX:
        raise ValueError("workload duration exceeds u64")
    period = Fraction(NS, 1) / rate
    offered_per_phase = duration * rate
    count = (offered_per_phase.numerator + offered_per_phase.denominator - 1) // offered_per_phase.denominator
    amplitude = int(period * jitter)
    rng = random.Random(seed)
    rows = []
    for phase in range(phases):
        previous = -1
        for index in range(count):
            offset = int(index * period)
            if index and amplitude:
                offset += rng.randint(-amplitude, amplitude)
                offset = max(previous + 1, min(offset, phase_ns - 1))
            previous = offset
            row = {"id": len(rows), "phase": phase, "offset_ns": phase * phase_ns + offset}
            row.update({key: ops_per_ms * cost for key, cost in zip(ITERATIONS, COSTS[phase % len(COSTS)])})
            rows.append(row)
    return validate_manifest(rows)


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("ascii")


def write_manifest(path, rows, config):
    path = Path(path)
    metadata_path = path.with_suffix(".json")
    if path.suffix.lower() != ".csv":
        raise ValueError("manifest output must end in .csv")
    if path.exists() or metadata_path.exists():
        raise FileExistsError("refusing to replace an existing manifest or metadata file")
    data = csv_bytes(validate_manifest(rows))
    metadata = {"schema": SCHEMA, "manifest_file": path.name,
                "sha256": hashlib.sha256(data).hexdigest(), "request_count": len(rows),
                "phase_count": rows[-1]["phase"] + 1,
                "total_operations_per_request": sum(rows[0][key] for key in ITERATIONS),
                "config": config,
                "arrival_rule": "ceil(rate * phase_seconds) requests per phase; first arrival anchored to phase start; remaining arrivals jittered within their phase"}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
    with metadata_path.open("x") as stream:
        json.dump(metadata, stream, indent=2)
        stream.write("\n")
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--ops-per-ms", required=True, type=int,
                        help="fixed operation-count unit chosen once during calibration")
    parser.add_argument("--rate", default="100")
    parser.add_argument("--phase-seconds", default="5")
    parser.add_argument("--phases", default=6, type=int)
    parser.add_argument("--seed", default=0, type=int)
    parser.add_argument("--jitter-fraction", default="0")
    args = parser.parse_args()
    config = {key: value for key, value in vars(args).items() if key != "output"}
    try:
        rows = generate(**config)
        metadata = write_manifest(args.output, rows, config)
    except (ValueError, OSError, ZeroDivisionError) as exc:
        parser.exit(2, f"workload_manifest: {exc}\n")
    print(json.dumps(metadata, indent=2))


if __name__ == "__main__":
    main()

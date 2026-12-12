# BackpressureOS final demo runbook — Zoom pending

For the course recording, use the current script. It shows the 1,500-request workload, launches the real scheduler on camera and checks the completion count from that run. The checked rehearsal took 25.52 seconds. The technical capture instructions and earlier rehearsal record follow below. [Current recording script](../output/presentation-script.md) · [Verified rehearsal](../results/vm-final-eval-20261211-tGsDKmev/terminal-rehearsal.json)

Target: a real Zoom recording of about **4 minutes 30 seconds**, never more than
5 minutes, presented by Hitansh Paliwal for CSE 506. This is preparation, not a
recording. The actual [terminal rehearsal](../results/demo/rehearsal-001/verification.json)
passed 1,500 requests, full integration and cleanup in 17.76 seconds. Its
[recording.cast](../results/demo/rehearsal-001/recording.cast) is not Zoom.
Evaluation-003 completed 630 workloads. The December 4 freshness recheck
accepted 629 and withheld the quiet full-versus-frozen comparison. Each of the
14 available comparisons has an unadjusted interval that includes zero.
[Freshness recheck](../results/review-fixes-20261204-jMot0g/archived-evaluation-recheck.json)

The five-page November 30 report passed its build gate and agent visual and
content review. A real accessible Zoom URL, verified instructor access, and
user technical review remain pending.
[November 30 report](../output/final-report/build-final-002/main.pdf) · [Local package receipt](../output/final-delivery-001/DELIVERY_STATUS.json)

The demo shows a finite workload running under the actual `bpos` scheduler,
then its request, control, and cleanup evidence. Explain M0–M2 as verified
mechanism results, M3 as replay/observation validation, and M4 as integrated
actuation and completed calibration. Present the available M5 estimates, their
uncertainty, and the observation that caused one comparison to be withheld.

## Rehearsal preparation

Use the Ubuntu VM checkout `/home/vboxuser/BackpressureOS`. Wait until the active
campaign is quiescent before building or rehearsing. Rehearse before recording,
using a new output directory every time. Keep an existing scheduler
or unrelated run untouched. The runner refuses an active scheduler and existing
project pins; investigate such a refusal instead of deleting pins manually.

Have the workspace release build, BPF object, and separate loader ready from
the reviewed source revision, together with the matching kernel tree. The build
commands and exact current hashes are in [REPRODUCE.md](REPRODUCE.md). Root access must already permit
the finite runner; do not enter or show a password in the recording. The commands
below describe the retained rehearsal and a later real Zoom recording. Keep
the verified rehearsal directory intact and use new outputs for any new run.

Use two terminals with readable fonts. Terminal A runs the finite experiment.
Terminal B inspects actual state and resulting artifacts. Close unrelated
windows and avoid process command-line dumps, credentials, or connection tokens.
Prepare the M2 plot and receipt for a brief explanation; label them as previously
recorded evidence, not the current live run.

The fixed demonstration manifest already exists and was used for rehearsal-001.
This is its generation recipe; do not rerun it over the existing file:

```bash
cd /home/vboxuser/BackpressureOS
/usr/bin/python3 scripts/workload_manifest.py \
  --output results/demo/demo-manifest-001.csv \
  --ops-per-ms 400000 --rate 100 --phase-seconds 5 --phases 3 \
  --seed 506 --jitter-fraction 0
```

This is a 1,500-request, three-cohort demonstration with a 15-second intended
arrival span. `400000` is a fixed operation-count unit, not a fresh calibrated
claim that the loop takes one millisecond. It is not the held-out evaluation
workload or evidence of contention by itself. Reuse the exact manifest for
rehearsal and recording; do not overwrite it. Choose a new numbered manifest
path if that path already exists. The finite runner will copy and hash it.

If rehearsal cannot drain within its recorded timeout, select a smaller fixed demo
manifest in advance, document the choice, and rehearse again. Preserve the
unsuccessful rehearsal. Do not change work within a paired evaluation.

## Optional finite terminal capture

After the campaign finishes and the command is reviewed, one command can
capture an honest terminal rehearsal. Run it as the ordinary user, with a new
outer output directory:

```bash
/usr/bin/python3 /home/vboxuser/BackpressureOS/scripts/demo_capture.py \
  --manifest /home/vboxuser/BackpressureOS/results/demo/demo-manifest-001.csv \
  --output /home/vboxuser/BackpressureOS/results/demo/rehearsal-NEW --timeout 90
```

Authenticate in the same terminal with `sudo -v` before capture. The wrapper
invokes the finite runner with `sudo -n` in that terminal session, so an expired
credential appears as a startup error in `runner.log`. It pins display activity
to CPU 4 when available and gives the child CPUs 0/1 before its preflight.
Roughly every half second, it shows actual UTC/elapsed time,
scheduler state, the latest saved controls and health, and three saved worker
observations. Missing data is shown as waiting. The display distinguishes
queue/held counts, application state, OS state, TID, runtime policy, actual CPU,
and cumulative service; `legend.json` preserves headers and meanings.

It preserves real timestamped ANSI frames in `recording.cast` (asciicast v2),
`frames.jsonl`, runner logs, the raw `run/` directory, `integration.json`, and
outer `verification.json`. It displays actual completion and cleanup results
and preserves failures. Ctrl-C forwards a normal stop to its owned finite
runner. No intermediate frame or successful result is fabricated.

**This is a terminal rehearsal, not a Zoom recording; no performance benefit
is inferred.** The capture script's live rehearsal passed:
[verification](../results/demo/rehearsal-001/verification.json),
[integration](../results/demo/rehearsal-001/integration.json), and
[actual cast](../results/demo/rehearsal-001/recording.cast). All 1,500 requests
drained, the full integration gate and cleanup passed, and the capture lasted
17.76 seconds. The required real Zoom recording and access check remain
separate gates. A replay of this cast must be described as a saved rehearsal,
not as a currently running scheduler or a Zoom submission.

## Recording sequence

| Time | Show and say |
|---|---|
| 0:00–0:35 | Introduce the moving-cost A→B→C pipeline. Explain that full queues already block producers; preferences matter while runnable workers compete. |
| 0:35–1:05 | Show the cost × bounded queue-correction rule and separate smoothing. Distinguish weights from CPU reservations and observation health from publication age. |
| 1:05–1:25 | Show the manifest header, fixed operations, SHA-256 metadata, source revision, and initially disabled scheduler. State CPU 1 workers / CPU 0 control. |
| 1:25–2:25 | Launch the finite `full` condition in Terminal A. While it runs, show live `enabled` and `ops=bpos`, real worker registration lines, observations, and controller output in Terminal B. |
| 2:25–3:20 | Read the finite receipt: all requests completed, manifest identity retained, controller terminal state, exit codes, no forced kills, disabled scheduler, no remaining owned pins. Inspect primary area and secondary latency only as this run's diagnostics. |
| 3:20–4:05 | Show the three-trial CPU allocation result and the freshness recheck. All 14 available M5 intervals include zero. Explain that the quiet full-versus-frozen comparison is withheld and the available results leave a benefit unestablished. [Allocation plot](../results/post-reboot-backend-002/steps/cpu-share.png) · [Freshness recheck](../results/review-fixes-20261204-jMot0g/archived-evaluation-recheck.json) |
| 4:05–4:30 | Explain VM and instrumentation limits, identify reproducibility artifacts, inherited `scx_simple` foundation, and AI assistance. End before five minutes. |

Terminal A, using a new output name for the recording:

```bash
/usr/bin/sudo /usr/bin/python3 /home/vboxuser/BackpressureOS/scripts/run_pipeline.py \
  --manifest /home/vboxuser/BackpressureOS/results/demo/demo-manifest-001.csv \
  --output /home/vboxuser/BackpressureOS/results/demo/recording-001 \
  --mode full --capacity 8 --worker-cpu 1 --control-cpu 0 \
  --timeout 60 --diagnostics
```

The runner owns attachment, benchmark/controller processes, evidence capture,
and normal cleanup. `--diagnostics` preserves actual kernel-consumed tuples and
run events. Retain the chosen instrumentation setting in the recorded receipt.
The full policy has no frozen multiplier; if explaining the calibration
comparators, use the completed calibration-003 selection: static `600,900,1500`
and frozen `1,1,1.25`. Do not present the 25% C score multiplier as a CPU share
or a demonstrated latency reduction.

The first post-reboot allocation series is retained as a failure: trial 2 had
a 264.598 ms publication gap and 15 expired reads. Concurrent package
installation may have contributed, but causation is unproven. The later clean
repeat reran the complete three-trial protocol with unchanged gates. Use its
actual receipt when presenting the current M2 result, and preserve the
[earlier diagnosis](../results/post-reboot-backend-001/steps-failure-diagnosis.json)
as engineering history. The frozen evaluation-003 driver separately adds
between-run durability; this is not evidence of a policy speedup.

Terminal B, first before launching, then again during execution:

```bash
cat /sys/kernel/sched_ext/state
cat /sys/kernel/sched_ext/root/ops
```

The `root/ops` file may be absent while disabled. During the active workload,
it must report `bpos`, and state must report `enabled`; attach failure is not a
successful scheduler demonstration. Inspect live output without editing it:

```bash
tail -n 8 results/demo/recording-001/benchmark.log
tail -n 4 results/demo/recording-001/weights.csv
tail -n 4 results/demo/recording-001/requests.observations.csv
```

The benchmark log identifies registered stage TIDs under SCHED_EXT. Worker
observations distinguish queue/held state, application wait/compute state,
operating-system state, CPU service, and runnable delay. Read the CSV header
before explaining fields. Do not call a held request runnable solely because
its held indicator is one. Controller rows distinguish computed weights from
publication readback; `kernel.csv` is the separate consumed-weight evidence.

After Terminal A exits, inspect the actual files:

```bash
/usr/bin/python3 scripts/analyze_integration.py \
  --run results/demo/recording-001 \
  --output results/demo/recording-001-integration.json
/usr/bin/python3 -m json.tool results/demo/recording-001/verification.json
/usr/bin/python3 -m json.tool results/demo/recording-001/analysis.json
cat /sys/kernel/sched_ext/state
tail -n 10 results/demo/recording-001/controller.log
tail -n 8 results/demo/recording-001/loader.log
```

Success requires `passed: true`, `cleanup_passed: true`, zero child exit codes,
no forced kills, `after.state: disabled`, no remaining pins, and analysis
`status: complete` with every scheduled ID completed. `state.jsonl` must capture
the active scheduler during the run. Use the analyzer's manifest identity and
full-drain identity checks; a CSV existing is insufficient evidence. Keep the
entire run directory, including source/binary hashes and manifest bytes.
Also require `full_integration_verified: true` from the separate integration
analyzer before calling the diagnostic rehearsal fully verified. Review its
limitations and preserve an unmet gate rather than rewording it as success.

## Failed rehearsal or interrupted demo

If the runner fails, show the failure honestly and retain its directory. Its
timeout and exception paths attempt to stop the benchmark, controller, then
loader and write a failure receipt. Interrupt the finite runner normally with
Ctrl-C when needed; do not bypass it by killing an unrelated scheduler. Check
the resulting receipt and disabled state before trying a fresh output path.
SIGKILL can prevent destructors, so a killed process is not proof of cleanup.
Any leftover scheduler or project pins require investigation, not an asserted
success or silent artifact deletion.

If the live run cannot finish in the recording budget, make another real
recording after a successful finite rehearsal. Do not splice a failed run into
a success claim or substitute an old screenshot for live state.

## Recording and submission gates

Record in Zoom using the user's actual account/workflow. No recording URL has
been created by this document. Keep the final duration at or below five minutes
and check audio, terminal readability, and that the active scheduler and cleanup
are visible. Add the real accessible Zoom link to the report only after the
recording exists. Confirm instructor access to that recording and to the
private implementation/evidence separately; the private GitHub URL alone does
not grant access. The user reviews the report, claims, recording, sharing
arrangement, and submission materials before submission.

The [read-only connector access check](../results/m6-access-check-001/verification.json)
returned GitHub 404. It could not establish access to the private repository or
instructor access; it does not prove the repository absent. No sharing changes
were made. Keep this gate pending until actual access is verified, independently
of the successful terminal rehearsal.

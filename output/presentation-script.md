# BackpressureOS live demo

Aim for about 3½ minutes. The five-minute limit leaves room to switch windows and let the audience read the terminal. In Zoom, share the screen that contains both the browser and the Ubuntu terminal. Italics are cues for you. [Hosted diagrams](https://backpressure-os-scheduler.brave-eel-2028.chatgpt.site) · [Course recording requirements, §4.3](reference/course-project.pdf)

### 0:00–0:30 · Three workers share one CPU

*Open **A queue builds at B**. Point to A, B and C as you follow one request.*

Hi, I’m Hitansh. Here’s the question behind BackpressureOS. Say a request has to go through A, then B, then C. Each one is a Linux thread, and all three share one CPU. B is still busy when the next request arrives. Should A get another turn and start that request, or would it help more to let B finish?

### 0:30–1:20 · How the scheduler decides

*Go to **Change the queue**. Leave six requests waiting before B. Turn **Use queue sizes** off, then back on. Give the audience a moment to see B’s bar move.*

We use two clues. First, how much CPU time does a worker spend on one request? If B takes twice as long as A to do its part, it needs more turns to keep up.

The other clue is where the requests are waiting. In this example the jobs cost the same, but six are waiting at B. Watch B’s share when I turn queue feedback on. B gets more time because it can move those requests along. If the pile moves to C, giving C a turn makes room for B again.

Every twenty milliseconds, the controller updates a weight for each worker. A bigger weight helps a worker get more CPU time when several are ready. If only one is ready, it can use the CPU on its own.

### 1:20–1:55 · Show the workload you are about to run

*Switch to the Ubuntu terminal. Have the three workload rows visible and the launch command ready. Point to the largest entry in each row, from C to A to B.*

Here’s what I’m actually going to run. It’s a small CPU benchmark. It sends a hundred requests a second for fifteen seconds. All 1,500 requests go through the same three workers. Each row here shows the work one request needs in that part of the run. For the first five seconds C has the biggest job. Then it moves to A, then to B. The total work in a request stays the same. Where it happens changes.

### 1:55–2:25 · Run it on camera

*Press Enter. Point to `state=enabled ops=bpos`, then to the live A, B and C rows when their `policy` column shows `7`. Say these lines while the workload is running. The arrivals last only 15 seconds.*

There’s `bpos`. See the sevens next to A, B and C? Linux has put all three workers under our scheduler. Up here are their requested weights. Watch those numbers change as the heavier work moves.

### 2:25–3:20 · Show what finished

*Keep the terminal visible through the final screen. Point to `Completion=complete`, `full_gate=True` and `cleanup=True`. Run the short results command below and leave its output visible. Read the values shown in your own run.*

The workload has finished and cleanup passed. Linux has detached our scheduler. Let’s check what reached the end. We sent 1,500 requests, and all 1,500 made it through C. This last line tells us the kernel recorded the weights it used while the workers ran.

So we started with three workers sharing a core, moved the expensive part of the job twice, and watched the scheduler change their weights while they ran. That’s BackpressureOS in action.

*Stop the Zoom recording here. The report covers the seven-policy comparison, uncertainty and performance results.*

### Set up the terminal before recording

Open a terminal on the Ubuntu VM as your usual user. Run these commands before you start Zoom recording. The last command shows one real request from the start of each five-second phase. Leave those rows visible. The terminal labels its own saved copy a rehearsal. Zoom records your live screen and narration for the submission.

```bash
cd /home/vboxuser/BackpressureOS
demo_dir=$(mktemp -d "$PWD/results/demo/talk-XXXXXXXX")
awk -F, 'NR == 1 || $2 != last { print } { last = $2 }' results/demo/demo-manifest-001.csv | column -t -s,
```

Paste the launch command into that terminal. Press Enter at the **Run it on camera** cue. For every rehearsal, repeat the `mktemp` line to get a fresh output directory.

```bash
python3 scripts/demo_capture.py --manifest results/demo/demo-manifest-001.csv --output "$demo_dir/live"
```

After the command returns, keep the final screen visible for a moment, then show the receipt from that same run.

```bash
jq '{sent: .completion.coverage.arrival_records, finished: .completion.coverage.completion_records, kernel_read_weights: .kernel_consumption_recorded}' "$demo_dir/live/integration.json"
```

During the run, `q` is the number waiting, `CPU` is the last core the worker used, and `count` counts stage computations. Use the receipt for the end-to-end completion count. If the run reports a failure, keep its output and rehearse again in a fresh directory. [Workload manifest](../results/demo/demo-manifest-001.json) · [Terminal runbook](../docs/DEMO_RUNBOOK.md#optional-finite-terminal-capture)

This exact command took 25.52 seconds in the checked rehearsal. The first display with all three workers enrolled appeared about five seconds after launch. It showed `policy=7` on CPU 1, and the final receipt recorded 1,500 arrivals, 1,500 completions and clean teardown. [Rehearsal receipt](../results/vm-final-eval-20261211-tGsDKmev/terminal-rehearsal.json) · [Saved terminal recording](../results/demo/talk-EUy9Oyzq/live/recording.cast)

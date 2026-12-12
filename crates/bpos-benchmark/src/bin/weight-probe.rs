//! Three independent continuously runnable workers; no pipeline or calibration.
//! The control thread uses each worker's POSIX thread CPU clock, never loop counts.
use bpos_ipc::{
    clock_ns, gettid, mono_ns, pin_current_thread, set_sched_ext, BpfMapFile, StageEntry,
    WeightPublisher, WeightVector, TASKS_PATH, WEIGHTS_PATH,
};
use std::fs::{self, File};
use std::io::{self, BufWriter, Write};
use std::path::PathBuf;
use std::sync::{
    atomic::{AtomicBool, AtomicU32, Ordering},
    mpsc, Arc,
};
use std::thread::{self, JoinHandle};
use std::time::Duration;

unsafe extern "C" {
    fn pthread_self() -> usize;
    fn pthread_getcpuclockid(thread: usize, clock: *mut i32) -> i32;
}
fn invalid(s: impl ToString) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, s.to_string())
}
struct Registration {
    tid: u32,
    map: BpfMapFile,
}
impl Registration {
    fn enter(stage: u32) -> io::Result<Self> {
        let map = BpfMapFile::from_pinned(TASKS_PATH)?;
        let tid = gettid()?;
        map.update(&tid, &StageEntry { stage, reserved: 0 })?;
        if let Err(e) = set_sched_ext(true) {
            let _ = map.delete(&tid);
            return Err(e);
        }
        Ok(Self { tid, map })
    }
}
impl Drop for Registration {
    fn drop(&mut self) {
        let _ = set_sched_ext(false);
        let _ = self.map.delete(&self.tid);
    }
}
struct Workers {
    stop: Arc<AtomicBool>,
    start: Arc<AtomicBool>,
    active_workers: Arc<AtomicU32>,
    handles: Vec<JoinHandle<io::Result<()>>>,
}
impl Drop for Workers {
    fn drop(&mut self) {
        self.stop();
        for h in self.handles.drain(..) {
            let _ = h.join();
        }
    }
}
impl Workers {
    fn stop(&self) {
        self.stop.store(true, Ordering::Release);
        for handle in &self.handles {
            handle.thread().unpark();
        }
    }
}
#[derive(Clone, Copy)]
struct Worker {
    stage: u32,
    tid: u32,
    clock: i32,
}
fn workers(cpu: usize, active_workers: u32) -> io::Result<(Workers, Vec<Worker>)> {
    let mut group = Workers {
        stop: Arc::new(AtomicBool::new(false)),
        start: Arc::new(AtomicBool::new(false)),
        active_workers: Arc::new(AtomicU32::new(active_workers)),
        handles: Vec::new(),
    };
    let (tx, rx) = mpsc::channel();
    for stage in 0..3 {
        let (stop, start, tx) = (group.stop.clone(), group.start.clone(), tx.clone());
        let active_workers = group.active_workers.clone();
        group.handles.push(thread::spawn(move || {
            let setup = (|| {
                pin_current_thread(&[cpu])?;
                let registration = Registration::enter(stage)?;
                let mut clock = 0;
                let err = unsafe { pthread_getcpuclockid(pthread_self(), &mut clock) };
                if err != 0 {
                    return Err(io::Error::from_raw_os_error(err));
                }
                Ok((registration, clock))
            })();
            let (registration, clock) = match setup {
                Ok(v) => v,
                Err(e) => {
                    let _ = tx.send(Err(e.to_string()));
                    return Err(e);
                }
            };
            tx.send(Ok(Worker {
                stage,
                tid: registration.tid,
                clock,
            }))
            .map_err(invalid)?;
            while !start.load(Ordering::Acquire) && !stop.load(Ordering::Acquire) {
                thread::sleep(Duration::from_millis(1));
            }
            let mut value = (stage as u64) + 1;
            while !stop.load(Ordering::Acquire) {
                if stage >= active_workers.load(Ordering::Acquire) {
                    thread::park();
                    continue;
                }
                for _ in 0..65_536 {
                    value ^= value << 7;
                    value ^= value >> 9;
                    value = value.wrapping_mul(0xd1342543de82ef95);
                }
                std::hint::black_box(value);
            }
            Ok(())
        }));
    }
    drop(tx);
    let mut info = Vec::new();
    for _ in 0..3 {
        info.push(
            rx.recv_timeout(Duration::from_secs(5))
                .map_err(invalid)?
                .map_err(invalid)?,
        );
    }
    info.sort_by_key(|w| w.stage);
    Ok((group, info))
}
#[derive(Clone, Copy)]
struct Phase {
    name: &'static str,
    ms: u64,
    weights: [u32; 3],
    kind: &'static str,
}
impl Phase {
    fn active_workers(&self) -> u32 {
        if self.name.starts_with("solo_") {
            1
        } else if self.kind == "pair" {
            2
        } else {
            3
        }
    }
}
fn phases(suite: &str) -> io::Result<Vec<Phase>> {
    let p = |name, ms, weights, kind| Phase {
        name,
        ms,
        weights,
        kind,
    };
    match suite {
        "solo" => Ok(vec![
            p("solo_favor_a", 5000, [2000, 500, 500], "live"),
            p("solo_favor_b", 5000, [500, 2000, 500], "live"),
            p("solo_expiry", 1500, [2000, 500, 500], "once"),
            p("pair_favor_b", 5000, [500, 2000, 500], "pair"),
        ]),
        "competition" => Ok(vec![
            p("pair_favor_a", 5000, [2000, 500, 500], "pair"),
            p("pair_favor_b", 5000, [500, 2000, 500], "pair"),
            p("three_favor_a", 5000, [2100, 450, 450], "live"),
            p("three_favor_b", 5000, [450, 2100, 450], "live"),
        ]),
        "steps" => Ok(vec![
            p("equal_before", 5000, [1000; 3], "live"),
            p("favor_a", 5000, [1500, 750, 750], "live"),
            p("favor_b", 5000, [750, 1500, 750], "live"),
            p("equal_after", 5000, [1000; 3], "live"),
            p("expiry", 1500, [1500, 750, 750], "once"),
        ]),
        "publication" => Ok(vec![
            p("unpublished", 500, [1000; 3], "absent"),
            p("alternating_stress", 5000, [2100, 600, 300], "stress"),
            p("invalid_low", 500, [149, 1500, 1351], "live"),
            p("invalid_high", 500, [2701, 150, 150], "live"),
            p("invalid_sum", 500, [1000, 1000, 999], "live"),
            p("zero_timestamp", 500, [1500, 750, 750], "zero"),
            p("future_timestamp", 500, [1500, 750, 750], "future"),
            p("stale_timestamp", 500, [1500, 750, 750], "stale"),
            p("missing_registration", 500, [1500, 750, 750], "no_stage"),
            p("invalid_stage", 500, [1500, 750, 750], "bad_stage"),
            p("valid_bounds", 500, [2700, 150, 150], "live"),
            p("expiry", 1500, [1500, 750, 750], "once"),
        ]),
        _ => Err(invalid(
            "suite must be publication, steps, competition, or solo",
        )),
    }
}
fn csv(path: PathBuf, header: &str) -> io::Result<BufWriter<File>> {
    let mut out = BufWriter::new(File::create_new(path)?);
    writeln!(out, "{header}")?;
    Ok(out)
}
fn sample(out: &mut impl Write, info: &[Worker], phase: &str) -> io::Result<()> {
    for w in info {
        let begin = mono_ns();
        let cpu_ns = clock_ns(w.clock)?;
        let end = mono_ns();
        let stat = fs::read_to_string(format!("/proc/self/task/{}/stat", w.tid))?;
        let fields: Vec<_> = stat
            .rsplit_once(')')
            .ok_or_else(|| invalid("invalid /proc stat"))?
            .1
            .split_whitespace()
            .collect();
        // Relative to field 3 (state): processor is field 39, policy is field 41.
        writeln!(
            out,
            "{phase},{},{},{begin},{end},{cpu_ns},{},{},{}",
            w.stage, w.tid, fields[0], fields[36], fields[38]
        )?;
    }
    Ok(())
}
fn run() -> io::Result<()> {
    let mut args = std::env::args().skip(1);
    let (mut output, mut suite, mut worker_cpu, mut control_cpu) =
        (None, String::from("steps"), 1usize, 0usize);
    while let Some(arg) = args.next() {
        let v = args
            .next()
            .ok_or_else(|| invalid(format!("missing value for {arg}")))?;
        match arg.as_str() {
            "--output" => output = Some(PathBuf::from(v)),
            "--suite" => suite = v,
            "--worker-cpu" => worker_cpu = v.parse().map_err(invalid)?,
            "--control-cpu" => control_cpu = v.parse().map_err(invalid)?,
            _ => return Err(invalid(format!("unknown option {arg}"))),
        }
    }
    if worker_cpu == control_cpu {
        return Err(invalid("worker and control CPUs must differ"));
    }
    let output =
        output.ok_or_else(|| invalid("--output required (existing fresh run directory)"))?;
    let phases = phases(&suite)?;
    pin_current_thread(&[control_cpu])?;
    let publisher = WeightPublisher::open(WEIGHTS_PATH)?;
    let task_map = BpfMapFile::from_pinned(TASKS_PATH)?;
    let mut published = csv(output.join("publications.csv"), "phase,begin_ns,end_ns,epoch,w_a,w_b,w_c,updated_mono_ns,present,ok,readback_end_ns,readback_epoch,readback_a,readback_b,readback_c,readback_updated_ns,readback_present")?;
    let mut samples = csv(
        output.join("cpu_samples.csv"),
        "phase,stage,tid,begin_ns,end_ns,cpu_ns,state,processor,policy",
    )?;
    let mut timeline = csv(
        output.join("phases.csv"),
        "phase,start_ns,end_ns,kind,w_a,w_b,w_c",
    )?;
    let (mut group, info) = workers(worker_cpu, phases[0].active_workers())?;
    let mut metadata = csv(
        output.join("workers.csv"),
        "stage,tid,clock_id,worker_cpu,control_cpu",
    )?;
    for w in &info {
        writeln!(
            metadata,
            "{},{},{},{worker_cpu},{control_cpu}",
            w.stage, w.tid, w.clock
        )?;
    }
    metadata.flush()?;
    group.start.store(true, Ordering::Release);
    let mut epoch = 1u32; // loader uses epoch 1 for the initial absent publication
    for phase in phases {
        let active = phase.active_workers();
        let previous = group.active_workers.swap(active, Ordering::AcqRel);
        for handle in group
            .handles
            .iter()
            .take(active as usize)
            .skip(previous as usize)
        {
            handle.thread().unpark();
        }
        for w in &info {
            if phase.kind == "no_stage" {
                task_map.delete(&w.tid)?;
            } else {
                task_map.update(
                    &w.tid,
                    &StageEntry {
                        stage: if phase.kind == "bad_stage" {
                            u32::MAX
                        } else {
                            w.stage
                        },
                        reserved: 0,
                    },
                )?;
            }
        }
        let begin = mono_ns();
        let deadline = begin + phase.ms * 1_000_000;
        let (mut next_publish, mut next_sample, mut count) = (begin, begin, 0);
        let interval = if phase.kind == "stress" {
            100_000
        } else {
            20_000_000
        };
        eprintln!(
            "phase={} start_ns={begin} duration_ms={}",
            phase.name, phase.ms
        );
        while mono_ns() < deadline {
            let now = mono_ns();
            if now >= next_publish && (phase.kind != "once" || count == 0) {
                epoch = epoch
                    .checked_add(1)
                    .ok_or_else(|| invalid("epoch overflow"))?;
                let weights = if phase.kind == "stress" && epoch.is_multiple_of(2) {
                    [300, 1800, 900]
                } else {
                    phase.weights
                };
                let timestamp = match phase.kind {
                    "zero" | "absent" => 0,
                    "future" => now + 1_000_000_000,
                    "stale" => now - 300_000_000,
                    _ => now,
                };
                let v = WeightVector {
                    epoch,
                    stage: weights,
                    updated_mono_ns: timestamp,
                };
                let start = mono_ns();
                let result = if phase.kind == "absent" {
                    publisher.withdraw(epoch)
                } else {
                    publisher.publish(v)
                };
                let end = mono_ns();
                let state = publisher.read()?;
                let readback_end = mono_ns();
                writeln!(published, "{},{start},{end},{epoch},{},{},{},{timestamp},{},{},{readback_end},{},{},{},{},{},{}",
                    phase.name, weights[0], weights[1], weights[2], u32::from(phase.kind != "absent"), u32::from(result.is_ok()),
                    state.value.epoch, state.value.stage[0], state.value.stage[1], state.value.stage[2], state.value.updated_mono_ns, state.present)?;
                result?;
                next_publish = now + interval;
                count += 1;
            }
            if now >= next_sample {
                sample(&mut samples, &info, phase.name)?;
                next_sample = now + 20_000_000;
            }
            let next = if phase.kind == "once" && count > 0 {
                next_sample
            } else {
                next_publish.min(next_sample)
            }
            .min(deadline);
            let remaining = next.saturating_sub(mono_ns());
            if remaining > 0 {
                thread::sleep(Duration::from_nanos(remaining));
            }
        }
        sample(&mut samples, &info, phase.name)?;
        let end = mono_ns();
        writeln!(
            timeline,
            "{},{begin},{end},{},{},{},{}",
            phase.name, phase.kind, phase.weights[0], phase.weights[1], phase.weights[2]
        )?;
        timeline.flush()?;
        samples.flush()?;
        published.flush()?;
    }
    group.stop();
    for h in group.handles.drain(..) {
        h.join().map_err(|_| invalid("worker panicked"))??;
    }
    eprintln!("probe completed; all workers joined and unenrolled");
    Ok(())
}
fn main() {
    if let Err(e) = run() {
        eprintln!("weight-probe: {e}");
        std::process::exit(1);
    }
}

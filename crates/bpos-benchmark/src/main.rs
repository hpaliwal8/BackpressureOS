//! Fixed-operation pipeline replay with authoritative observations and durable logs.
use bpos_ipc::{
    gettid, mono_ns, parse_cpus, pin_current_thread, process_identity, set_sched_ext,
    thread_cpu_ns, thread_observation, BpfMapFile, Snapshot, StageEntry, TelemetryMap,
    ThreadObservation, MAX_CONTROLLER_INTERVAL_MS, MAX_OBSERVER_INTERVAL_MS, TASKS_PATH,
    TELEMETRY_PATH, WORKER_FINISHED,
};
use std::collections::VecDeque;
use std::fs::{self, File};
use std::io::{self, BufWriter, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Condvar, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const TERMINAL_ACK_GRACE_MS: u64 = 1_000;

fn invalid(e: impl ToString) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, e.to_string())
}
#[derive(Clone)]
struct Config {
    manifest: Option<PathBuf>,
    jobs: usize,
    phase_jobs: usize,
    rate: f64,
    ops_per_ms: u64,
    capacity: usize,
    delay_ms: u64,
    worker_cpus: Vec<usize>,
    generator_cpu: usize,
    sched_ext: bool,
    csv: PathBuf,
    telemetry: PathBuf,
    freeze_after_ms: Option<u64>,
    observer_ms: u64,
    observer_read_under_lock: bool,
    require_controller: bool,
}
fn config() -> io::Result<Config> {
    let mut c = Config {
        manifest: None,
        jobs: 360,
        phase_jobs: 120,
        rate: 130.,
        ops_per_ms: 400_000,
        capacity: 16,
        delay_ms: 1500,
        worker_cpus: vec![1],
        generator_cpu: 0,
        sched_ext: false,
        csv: "results/requests.csv".into(),
        telemetry: TELEMETRY_PATH.into(),
        freeze_after_ms: None,
        observer_ms: 20,
        observer_read_under_lock: false,
        require_controller: false,
    };
    let mut args = std::env::args().skip(1);
    while let Some(a) = args.next() {
        match a.as_str() {
            "--help" => {
                println!("bpos-benchmark --manifest FILE --csv FILE --telemetry /dev/shm/UNIQUE [--worker-cpus 1] [--generator-cpu 0] [--capacity 8] [--delay-ms 1500] [--sched-ext] [--require-controller] [--observer-freeze-after-ms N] [--observer-ms 20] [--observer-read-under-lock]; synthetic fallback: --jobs N --phase-jobs N --rate R --ops-per-ms N; --calibrate prints operations per nominal ms");
                std::process::exit(0);
            }
            "--sched-ext" => {
                c.sched_ext = true;
                continue;
            }
            "--require-controller" => {
                c.require_controller = true;
                continue;
            }
            "--observer-read-under-lock" => {
                c.observer_read_under_lock = true;
                continue;
            }
            "--calibrate" => {
                cpu_burn(200_000);
                let t = thread_cpu_ns();
                cpu_burn(3_000_000);
                println!(
                    "{}",
                    3_000_000u64 * 1_000_000 / (thread_cpu_ns() - t).max(1)
                );
                std::process::exit(0);
            }
            _ => {}
        }
        let v = args
            .next()
            .ok_or_else(|| invalid(format!("missing value for {a}")))?;
        match a.as_str() {
            "--manifest" => c.manifest = Some(v.into()),
            "--csv" => c.csv = v.into(),
            "--telemetry" => c.telemetry = v.into(),
            "--jobs" => c.jobs = v.parse().map_err(invalid)?,
            "--phase-jobs" => c.phase_jobs = v.parse().map_err(invalid)?,
            "--rate" => c.rate = v.parse().map_err(invalid)?,
            "--ops-per-ms" => c.ops_per_ms = v.parse().map_err(invalid)?,
            "--capacity" => c.capacity = v.parse().map_err(invalid)?,
            "--delay-ms" => c.delay_ms = v.parse().map_err(invalid)?,
            "--worker-cpus" => c.worker_cpus = parse_cpus(&v)?,
            "--generator-cpu" => c.generator_cpu = v.parse().map_err(invalid)?,
            "--observer-freeze-after-ms" => c.freeze_after_ms = Some(v.parse().map_err(invalid)?),
            "--observer-ms" => c.observer_ms = v.parse().map_err(invalid)?,
            _ => return Err(invalid(format!("unknown {a}"))),
        }
    }
    if c.capacity == 0
        || c.capacity > u32::MAX as usize
        || c.jobs == 0
        || c.phase_jobs == 0
        || !c.rate.is_finite()
        || c.rate <= 0.
        || c.ops_per_ms == 0
        || c.ops_per_ms > 100_000_000
        || !(1..=MAX_OBSERVER_INTERVAL_MS).contains(&c.observer_ms)
    {
        return Err(invalid("invalid workload or observer configuration"));
    }
    if c.worker_cpus.contains(&c.generator_cpu) {
        return Err(invalid("workers and control must use distinct CPUs"));
    }
    Ok(c)
}
#[derive(Clone, Debug)]
struct Request {
    id: usize,
    phase: u64,
    offset: u64,
    iterations: [u64; 3],
}
const MANIFEST_FIELDS: [&str; 6] = [
    "id",
    "phase",
    "offset_ns",
    "iterations_a",
    "iterations_b",
    "iterations_c",
];
const MAX_STAGE_ITERATIONS: u64 = 500_000_000;

fn manifest_field(field: &str) -> &str {
    // Header names and unsigned decimals cannot contain embedded quotes or commas.
    field
        .strip_prefix('"')
        .and_then(|rest| rest.strip_suffix('"'))
        .unwrap_or(field)
}

fn parse_manifest(text: &str) -> io::Result<Vec<Request>> {
    // Match the Python CSV reader for plain and quoted decimal fields and line endings.
    let normalized;
    let text = if text.contains('\r') {
        normalized = text.replace("\r\n", "\n").replace('\r', "\n");
        &normalized
    } else {
        text
    };
    let mut lines = text.lines();
    if !lines
        .next()
        .is_some_and(|line| line.split(',').map(manifest_field).eq(MANIFEST_FIELDS))
    {
        return Err(invalid("manifest header/schema mismatch"));
    }
    let mut out: Vec<Request> = Vec::new();
    let mut sum = None;
    for line in lines {
        let v: Vec<u64> = line
            .split(',')
            .map(manifest_field)
            .map(|field| {
                if !field.bytes().all(|byte| byte.is_ascii_digit()) {
                    return Err(invalid("manifest fields must be unsigned decimal integers"));
                }
                field.parse().map_err(invalid)
            })
            .collect::<Result<_, _>>()?;
        if v.len() != MANIFEST_FIELDS.len()
            || v[0] != out.len() as u64
            || v[3..]
                .iter()
                .any(|&n| !(1..=MAX_STAGE_ITERATIONS).contains(&n))
        {
            return Err(invalid("invalid manifest row"));
        }
        match out.last() {
            Some(last) if v[2] <= last.offset => return Err(invalid("manifest offset ordering")),
            Some(last) if !(last.phase..=last.phase.saturating_add(1)).contains(&v[1]) => {
                return Err(invalid("manifest phases must advance one at a time"));
            }
            None if v[1] != 0 => return Err(invalid("manifest phases must start at zero")),
            _ => {}
        }
        let total = v[3..].iter().sum::<u64>();
        if sum.is_some_and(|n| n != total) {
            return Err(invalid("unequal total operations"));
        }
        sum = Some(total);
        out.push(Request {
            id: v[0] as usize,
            phase: v[1],
            offset: v[2],
            iterations: [v[3], v[4], v[5]],
        });
    }
    if out.is_empty() {
        return Err(invalid("empty manifest"));
    }
    Ok(out)
}
struct Job {
    spec: Request,
    finished: AtomicU64,
}
struct Admission {
    id: usize,
    attempted_ns: u64,
    admitted_ns: Option<u64>,
}
enum Producer<'a> {
    Generator(&'a mut Admission),
    Worker(usize),
}
struct State {
    queues: [VecDeque<Arc<Job>>; 3],
    closed: [bool; 3],
    snapshot: Snapshot,
}
struct Pipeline {
    state: Mutex<State>,
    data_ready: [Condvar; 3],
    space_ready: [Condvar; 3],
    cap: usize,
}
impl Pipeline {
    fn new(snapshot: Snapshot, cap: usize) -> Self {
        Self {
            state: Mutex::new(State {
                queues: std::array::from_fn(|_| VecDeque::new()),
                closed: [false; 3],
                snapshot,
            }),
            data_ready: std::array::from_fn(|_| Condvar::new()),
            space_ready: std::array::from_fn(|_| Condvar::new()),
            cap,
        }
    }

    fn push(&self, producer: Producer<'_>, job: Arc<Job>) -> io::Result<()> {
        let mut s = self
            .state
            .lock()
            .map_err(|_| io::Error::other("pipeline poisoned"))?;
        let stage = match producer {
            Producer::Generator(_) => {
                s.snapshot.offered += 1;
                0
            }
            Producer::Worker(i) => {
                s.snapshot.worker_state[i] = 3;
                i + 1
            }
        };
        while s.queues[stage].len() == self.cap && !s.closed[stage] {
            s = self.space_ready[stage]
                .wait(s)
                .map_err(|_| io::Error::other("pipeline poisoned"))?;
        }
        if s.closed[stage] {
            return Err(io::Error::other("queue closed"));
        }
        s.queues[stage].push_back(job);
        s.snapshot.queued[stage] = s.queues[stage].len() as u32;
        match producer {
            Producer::Generator(admission) => admission.admitted_ns = Some(mono_ns()),
            Producer::Worker(i) => {
                s.snapshot.held[i] = 0;
                s.snapshot.worker_state[i] = 1;
            }
        }
        self.data_ready[stage].notify_one();
        Ok(())
    }
    fn pop(&self, stage: usize) -> Option<Arc<Job>> {
        let mut s = self.state.lock().unwrap();
        s.snapshot.worker_state[stage] = 1;
        while s.queues[stage].is_empty() && !s.closed[stage] {
            s = self.data_ready[stage].wait(s).unwrap();
        }
        let job = s.queues[stage].pop_front()?;
        s.snapshot.queued[stage] = s.queues[stage].len() as u32;
        s.snapshot.held[stage] = 1;
        s.snapshot.worker_state[stage] = 2;
        s.snapshot.stage_phase[stage] = job.spec.phase;
        self.space_ready[stage].notify_one();
        Some(job)
    }
    fn close(&self, stage: usize) {
        let mut s = self.state.lock().unwrap();
        s.closed[stage] = true;
        self.data_ready[stage].notify_all();
        self.space_ready[stage].notify_all();
    }
}
struct Registration {
    tid: u32,
    map: BpfMapFile,
}
impl Registration {
    fn enter(stage: usize) -> io::Result<Self> {
        let tid = gettid()?;
        let map = BpfMapFile::from_pinned(TASKS_PATH)?;
        map.update(
            &tid,
            &StageEntry {
                stage: stage as u32,
                reserved: 0,
            },
        )?;
        if let Err(e) = set_sched_ext(true) {
            let _ = map.delete(&tid);
            return Err(e);
        }
        eprintln!("registered stage={stage} tid={tid} SCHED_EXT");
        Ok(Self { tid, map })
    }
}
impl Drop for Registration {
    fn drop(&mut self) {
        let _ = set_sched_ext(false);
        let _ = self.map.delete(&self.tid);
    }
}
#[inline(never)]
fn cpu_burn(n: u64) {
    let mut x = 0x9e3779b97f4a7c15u64;
    for _ in 0..n {
        x ^= x << 7;
        x ^= x >> 9;
        x = x.wrapping_mul(0xd1342543de82ef95);
    }
    std::hint::black_box(x);
}
fn worker(
    stage: usize,
    p: Arc<Pipeline>,
    c: Config,
    mut completions: Option<File>,
    mut events: File,
    ready: mpsc::Sender<()>,
) -> io::Result<()> {
    let result = (|| {
        pin_current_thread(&c.worker_cpus)?;
        let tid = gettid()?;
        let _registration = if c.sched_ext {
            Some(Registration::enter(stage)?)
        } else {
            None
        };
        let identity = thread_observation(std::process::id(), tid)?;
        {
            let mut s = p.state.lock().unwrap();
            s.snapshot.worker_tids[stage] = tid;
            s.snapshot.worker_start_ticks[stage] = identity.start_ticks;
        }
        ready.send(()).map_err(io::Error::other)?;
        drop(ready);
        let mut last_phase = None;
        while let Some(job) = p.pop(stage) {
            let began = mono_ns();
            if last_phase != Some(job.spec.phase) {
                writeln!(events, "{stage},{},{},{began}", job.spec.id, job.spec.phase)?;
                last_phase = Some(job.spec.phase);
            }
            let cpu = thread_cpu_ns();
            cpu_burn(job.spec.iterations[stage]);
            let elapsed = thread_cpu_ns() - cpu;
            let now = mono_ns();
            {
                let mut s = p.state.lock().unwrap();
                s.snapshot.count[stage] += 1;
                s.snapshot.compute_cpu_ns[stage] += elapsed;
                s.snapshot.last_sample_ns[stage] = now;
            }
            if stage < 2 {
                p.push(Producer::Worker(stage), job)?;
            } else {
                {
                    p.state.lock().unwrap().snapshot.worker_state[stage] = 5;
                }
                job.finished.store(now, Ordering::Release);
                // One userspace write_all per row. Preserve and classify a partial tail
                // if interrupted; fsync at normal completion is not crash recovery.
                completions
                    .as_mut()
                    .unwrap()
                    .write_all(format!("{},{}\n", job.spec.id, now).as_bytes())?;
                let mut s = p.state.lock().unwrap();
                s.snapshot.completed += 1;
                s.snapshot.held[stage] = 0;
            }
        }
        {
            let mut s = p.state.lock().unwrap();
            // Commit the final counters and finished state together. An
            // in-flight observer discards its OS reading for a finished stage.
            let obs = thread_observation(std::process::id(), tid)?;
            s.snapshot.worker_state[stage] = WORKER_FINISHED;
            s.snapshot.worker_cpu_ns[stage] = obs.cpu_ns;
            s.snapshot.runnable_delay_ns[stage] = obs.runnable_delay_ns;
            s.snapshot.os_state[stage] = b'X' as u32;
        }
        if let Some(f) = completions {
            f.sync_data()?;
        }
        events.sync_data()?;
        Ok(())
    })();
    if result.is_err() {
        for i in 0..3 {
            p.close(i);
        }
    }
    if stage < 2 {
        p.close(stage + 1);
    }
    result
}
fn output(path: PathBuf, header: &str) -> io::Result<File> {
    if let Some(parent) = path.parent().filter(|p| !p.as_os_str().is_empty()) {
        fs::create_dir_all(parent)?;
    }
    let mut f = File::create_new(path)?;
    writeln!(f, "{header}")?;
    Ok(f)
}

fn read_workers(source: &Snapshot) -> [Option<ThreadObservation>; 3] {
    std::array::from_fn(|i| {
        let tid = source.worker_tids[i];
        if tid == 0 || source.worker_state[i] == WORKER_FINISHED {
            return None;
        }
        thread_observation(source.source_pid, tid)
            .ok()
            .filter(|sample| sample.start_ticks == source.worker_start_ticks[i])
    })
}

fn merge_worker_readings(
    snapshot: &mut Snapshot,
    source: &Snapshot,
    readings: [Option<ThreadObservation>; 3],
    runtime_policy: &mut [i32; 3],
    actual_cpu: &mut [i32; 3],
) -> Option<bool> {
    // A registration during /proc I/O belongs to the next observation.
    if snapshot.worker_tids != source.worker_tids
        || snapshot.worker_start_ticks != source.worker_start_ticks
    {
        return None;
    }
    let mut healthy = true;
    for (i, reading) in readings.into_iter().enumerate() {
        if snapshot.worker_state[i] == WORKER_FINISHED {
            continue;
        }
        if let Some(sample) = reading {
            snapshot.worker_cpu_ns[i] = sample.cpu_ns;
            snapshot.runnable_delay_ns[i] = sample.runnable_delay_ns;
            snapshot.os_state[i] = sample.state.into();
            runtime_policy[i] = sample.policy;
            actual_cpu[i] = sample.cpu;
            healthy &= matches!(sample.state, b'R' | b'S' | b'D');
        } else {
            healthy = false;
        }
    }
    Some(healthy)
}

struct Observation {
    snapshot: Snapshot,
    duration_ns: u64,
    lock_hold_ns: u64,
}

fn sample_pipeline(
    p: &Pipeline,
    map: &TelemetryMap,
    c: &Config,
    runtime_policy: &mut [i32; 3],
    actual_cpu: &mut [i32; 3],
    sample_start: u64,
) -> Option<Observation> {
    let mut state = p.state.try_lock().ok()?;
    let mut acquired = mono_ns();
    let source = state.snapshot;
    let mut prior_hold = 0;
    let readings = if c.observer_read_under_lock {
        read_workers(&source)
    } else {
        prior_hold = mono_ns() - acquired;
        drop(state);
        let readings = read_workers(&source);
        state = p.state.lock().expect("pipeline poisoned");
        acquired = mono_ns();
        readings
    };
    let healthy = merge_worker_readings(
        &mut state.snapshot,
        &source,
        readings,
        runtime_policy,
        actual_cpu,
    )?;
    let duration_ns = mono_ns() - sample_start;
    state.snapshot.healthy = healthy && duration_ns <= c.observer_ms * 1_000_000;
    state.snapshot.observed_mono_ns = sample_start;
    let snapshot = state.snapshot;
    map.publish(&snapshot);
    let lock_hold_ns = prior_hold + (mono_ns() - acquired);
    drop(state);
    Some(Observation {
        snapshot,
        duration_ns,
        lock_hold_ns,
    })
}
fn observe(
    p: Arc<Pipeline>,
    map: Arc<TelemetryMap>,
    stop: Arc<AtomicBool>,
    c: Config,
    mut log: File,
    ready: mpsc::Sender<()>,
) -> io::Result<()> {
    pin_current_thread(&[c.generator_cpu])?;
    let started = mono_ns();
    let start_cpu = thread_cpu_ns();
    ready.send(()).map_err(io::Error::other)?;
    drop(ready);
    let mut samples = 0u64;
    let mut runtime_policy = [-1; 3];
    let mut actual_cpu = [-1; 3];
    let mut frame = Vec::with_capacity(1024);
    loop {
        let terminal = stop.load(Ordering::Acquire);
        // Fault injection leaves this timer running but never refreshes observations.
        let frozen = c
            .freeze_after_ms
            .is_some_and(|ms| mono_ns() - started >= ms * 1_000_000);
        if !frozen {
            let sample_start = mono_ns();
            if let Some(observation) = sample_pipeline(
                &p,
                &map,
                &c,
                &mut runtime_policy,
                &mut actual_cpu,
                sample_start,
            ) {
                let snap = observation.snapshot;
                samples += 1;
                frame.clear();
                for i in 0..3 {
                    writeln!(
                        frame,
                        "{sample_start},{},{},{},{i},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{}",
                        snap.run_id,
                        u32::from(snap.healthy),
                        u32::from(snap.done),
                        snap.queued[i],
                        snap.held[i],
                        snap.worker_state[i],
                        snap.os_state[i],
                        snap.worker_tids[i],
                        snap.worker_cpu_ns[i],
                        snap.runnable_delay_ns[i],
                        snap.count[i],
                        snap.compute_cpu_ns[i],
                        snap.stage_phase[i],
                        snap.last_sample_ns[i],
                        observation.duration_ns,
                        runtime_policy[i],
                        actual_cpu[i],
                        snap.worker_start_ticks[i],
                        observation.lock_hold_ns
                    )?;
                }
                log.write_all(&frame)?;
            }
        }
        if terminal {
            break;
        }
        thread::sleep(Duration::from_millis(c.observer_ms));
    }
    log.sync_data()?;
    eprintln!(
        "observer_cpu_ns={} observer_wall_ns={} observer_samples={samples}",
        thread_cpu_ns() - start_cpu,
        mono_ns() - started
    );
    Ok(())
}
struct OwnedTelemetry {
    map: Arc<TelemetryMap>,
    path: PathBuf,
}
impl Drop for OwnedTelemetry {
    fn drop(&mut self) {
        if self.map.is_current(&self.path).unwrap_or(false) {
            if let Err(e) = fs::remove_file(&self.path) {
                eprintln!("telemetry cleanup: {e}");
            }
        }
    }
}

fn replay(
    p: &Pipeline,
    jobs: &[Arc<Job>],
    arrivals: File,
    start: u64,
    admissions: &mut Vec<Admission>,
) -> io::Result<()> {
    let mut arrivals = BufWriter::new(arrivals);
    for job in jobs {
        let Request {
            id,
            phase,
            offset,
            iterations: [a, b, c],
        } = job.spec;
        let intended = start + offset;
        writeln!(arrivals, "{id},{phase},{intended},{a},{b},{c}")?;
    }
    arrivals.flush()?;
    arrivals.get_ref().sync_data()?;
    let now = mono_ns();
    let first_arrival = start + jobs[0].spec.offset;
    if now > first_arrival {
        return Err(io::Error::other(format!(
            "arrivals journal missed the first scheduled arrival by {} ns. Increase --delay-ms",
            now - first_arrival
        )));
    }

    for job in jobs {
        let intended = start + job.spec.offset;
        let now = mono_ns();
        if intended > now {
            thread::sleep(Duration::from_nanos(intended - now));
        }
        let mut admission = Admission {
            id: job.spec.id,
            attempted_ns: mono_ns(),
            admitted_ns: None,
        };
        let result = p.push(Producer::Generator(&mut admission), job.clone());
        admissions.push(admission);
        result?;
    }
    Ok(())
}

fn write_admissions(file: File, admissions: &[Admission]) -> io::Result<()> {
    let mut out = BufWriter::new(file);
    for row in admissions {
        write!(out, "{},{},", row.id, row.attempted_ns)?;
        if let Some(admitted) = row.admitted_ns {
            write!(out, "{admitted}")?;
        }
        writeln!(out)?;
    }
    out.flush()?;
    out.get_ref().sync_data()
}

fn run() -> io::Result<()> {
    let c = config()?;
    pin_current_thread(&[c.generator_cpu])?;
    let specs = if let Some(path) = &c.manifest {
        parse_manifest(&fs::read_to_string(path)?)?
    } else {
        eprintln!("synthetic fixed operations; no per-invocation calibration");
        (0..c.jobs)
            .map(|id| Request {
                id,
                phase: (id / c.phase_jobs) as u64,
                offset: (id as f64 * 1e9 / c.rate) as u64,
                iterations: [[2, 3, 4], [4, 2, 3], [3, 4, 2]][(id / c.phase_jobs) % 3]
                    .map(|v| v * c.ops_per_ms),
            })
            .collect()
    };
    let delay_ns = c
        .delay_ms
        .checked_mul(1_000_000)
        .ok_or_else(|| invalid("--delay-ms overflow"))?;
    let last_offset = specs.last().expect("workload is nonempty").offset;
    let jobs: Vec<_> = specs
        .into_iter()
        .map(|spec| {
            Arc::new(Job {
                spec,
                finished: AtomicU64::new(0),
            })
        })
        .collect();
    let arrivals = output(
        c.csv.with_extension("arrivals.csv"),
        "id,phase,intended_ns,iterations_a,iterations_b,iterations_c",
    )?;
    let admissions_file = output(
        c.csv.with_extension("admissions.csv"),
        "id,attempted_ns,admitted_ns",
    )?;
    let mut admissions = Vec::with_capacity(jobs.len());
    let completions = output(c.csv.with_extension("completions.csv"), "id,finished_ns")?;
    completions.sync_data()?;
    let obslog=output(c.csv.with_extension("observations.csv"),"time_ns,run_id,healthy,done,stage,queued,held,worker_state,os_state,tid,cpu_ns,runnable_delay_ns,count,compute_cpu_ns,phase,last_sample_ns,observation_duration_ns,runtime_policy,actual_cpu,start_ticks,observer_lock_hold_ns")?;
    let mut final_csv = output(
        c.csv.clone(),
        "id,phase,intended_ns,finished_ns,latency_ms,iterations_a,iterations_b,iterations_c",
    )?;
    let mut event_files = Vec::new();
    for i in 0..3 {
        event_files.push(output(
            c.csv.with_extension(format!("stage-{i}.csv")),
            "stage,id,phase,observed_ns",
        )?);
    }
    let map = Arc::new(TelemetryMap::create(&c.telemetry, c.capacity as u32)?);
    let _owned = OwnedTelemetry {
        map: map.clone(),
        path: c.telemetry.clone(),
    };
    let snap = Snapshot {
        capacity: c.capacity as u32,
        run_id: mono_ns(),
        source_pid: std::process::id(),
        source_start_ticks: process_identity(std::process::id())?.0,
        ..Snapshot::default()
    };
    map.publish(&snap);
    let p = Arc::new(Pipeline::new(snap, c.capacity));
    let (ready, started) = mpsc::channel();
    let mut workers = Vec::new();
    let mut completion_file = Some(completions);
    for (i, events) in event_files.into_iter().enumerate() {
        let (p, c) = (p.clone(), c.clone());
        let f = if i == 2 { completion_file.take() } else { None };
        let ready = ready.clone();
        workers.push(thread::spawn(move || worker(i, p, c, f, events, ready)));
    }
    let stop = Arc::new(AtomicBool::new(false));
    let (op, om, os, oc) = (p.clone(), map.clone(), stop.clone(), c.clone());
    let observer = thread::spawn(move || observe(op, om, os, oc, obslog, ready));
    let preparation = (0..=workers.len()).try_for_each(|_| {
        started
            .recv()
            .map_err(|_| io::Error::other("worker or observer exited during setup"))
    });
    // Arm the replay only once every thread has finished affinity and worker
    // enrollment. Journal the absolute schedule before admitting any request.
    let start = preparation.and_then(|()| {
        mono_ns()
            .checked_add(delay_ns)
            .filter(|&start| start.checked_add(last_offset).is_some())
            .ok_or_else(|| invalid("arrival schedule overflows the monotonic clock"))
    });
    let (start, mut failed) = match start {
        Ok(start) => (
            Some(start),
            replay(&p, &jobs, arrivals, start, &mut admissions).err(),
        ),
        Err(e) => (None, Some(e)),
    };
    p.close(0);
    for h in workers {
        match h.join() {
            Ok(Ok(())) => {}
            Ok(Err(e)) => failed = Some(e),
            Err(_) => failed = Some(io::Error::other("worker panicked")),
        }
    }
    {
        p.state.lock().unwrap().snapshot.done = failed.is_none();
    }
    // Keep fresh terminal observations available until the controller has reset
    // its backend and flushed its receipt, with a finite standalone/fault limit.
    let ack_timeout_ms = if c.require_controller {
        c.observer_ms + MAX_CONTROLLER_INTERVAL_MS + TERMINAL_ACK_GRACE_MS
    } else {
        TERMINAL_ACK_GRACE_MS
    };
    let ack_deadline = Instant::now() + Duration::from_millis(ack_timeout_ms);
    while failed.is_none()
        && !map.terminal_acknowledged(snap.run_id)
        && Instant::now() < ack_deadline
    {
        thread::sleep(Duration::from_millis(5));
    }
    if c.require_controller && failed.is_none() && !map.terminal_acknowledged(snap.run_id) {
        failed = Some(io::Error::other(
            "terminal controller acknowledgement timed out",
        ));
    }
    stop.store(true, Ordering::Release);
    match observer.join() {
        Ok(Ok(())) => {}
        Ok(Err(e)) => failed = Some(e),
        Err(_) => failed = Some(io::Error::other("observer panicked")),
    }
    let admissions_result = write_admissions(admissions_file, &admissions);
    if let Some(start) = start {
        for job in &jobs {
            let Request {
                id,
                phase,
                offset,
                iterations: [a, b, c],
            } = job.spec;
            let intended = start + offset;
            let finished = job.finished.load(Ordering::Acquire);
            let latency_ms = if finished >= intended {
                (finished - intended) as f64 / 1e6
            } else {
                f64::NAN
            };
            writeln!(
                final_csv,
                "{id},{phase},{intended},{finished},{latency_ms},{a},{b},{c}"
            )?;
        }
    }
    final_csv.sync_data()?;
    admissions_result?;
    eprintln!(
        "completed={}/{} run_id={} start_ns={}",
        p.state.lock().unwrap().snapshot.completed,
        jobs.len(),
        snap.run_id,
        start.map_or_else(|| "unarmed".to_string(), |start| start.to_string())
    );
    if let Some(e) = failed {
        return Err(e);
    }
    Ok(())
}
fn main() {
    if let Err(e) = run() {
        eprintln!("bpos-benchmark: {e}");
        std::process::exit(1);
    }
}
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn blocked_admission_records_queue_entry_only_if_space_opens() {
        for close in [false, true] {
            let p = Arc::new(Pipeline::new(Snapshot::default(), 1));
            let admit = |p: &Pipeline, id| {
                let job = Arc::new(Job {
                    spec: Request {
                        id,
                        phase: 0,
                        offset: 0,
                        iterations: [1; 3],
                    },
                    finished: AtomicU64::new(0),
                });
                let mut row = Admission {
                    id,
                    attempted_ns: mono_ns(),
                    admitted_ns: None,
                };
                let result = p.push(Producer::Generator(&mut row), job);
                (row, result)
            };
            let (first, result) = admit(&p, 0);
            result.unwrap();
            assert!(first.admitted_ns.unwrap() >= first.attempted_ns);

            let (send, recv) = mpsc::channel();
            let producer = p.clone();
            let thread = thread::spawn(move || send.send(admit(&producer, 1)).unwrap());
            let timeout = Duration::from_secs(5);
            let deadline = Instant::now() + timeout;
            while p.state.lock().unwrap().snapshot.offered != 2 {
                assert!(
                    Instant::now() < deadline,
                    "generator did not reach full queue"
                );
                thread::yield_now();
            }
            let released = mono_ns();
            if close {
                p.close(0);
            } else {
                assert_eq!(p.pop(0).unwrap().spec.id, 0);
            }
            let (second, result) = recv.recv_timeout(timeout).unwrap();
            assert!(second.attempted_ns <= released);
            if close {
                assert!(result.is_err());
                assert!(second.admitted_ns.is_none());
            } else {
                result.unwrap();
                assert!(second.admitted_ns.unwrap() >= released);
                assert_eq!(p.pop(0).unwrap().spec.id, 1);
            }
            thread.join().unwrap();
        }
    }

    #[test]
    fn a_read_in_flight_cannot_overwrite_finished_or_replaced_workers() {
        let source = Snapshot {
            worker_tids: [10, 11, 12],
            worker_start_ticks: [1; 3],
            worker_state: [2; 3],
            ..Snapshot::default()
        };
        let mut snapshot = source;
        snapshot.worker_state[0] = WORKER_FINISHED;
        snapshot.worker_cpu_ns[0] = 500;
        snapshot.runnable_delay_ns[0] = 300;
        snapshot.os_state[0] = b'X'.into();
        let reading = Some(ThreadObservation {
            state: b'R',
            start_ticks: 1,
            cpu_ns: 100,
            runnable_delay_ns: 50,
            cpu: 1,
            policy: 7,
        });
        let mut policy = [7; 3];
        let mut cpu = [1; 3];
        assert_eq!(
            merge_worker_readings(&mut snapshot, &source, [reading; 3], &mut policy, &mut cpu),
            Some(true)
        );
        assert_eq!(snapshot.worker_cpu_ns, [500, 100, 100]);
        assert_eq!(snapshot.runnable_delay_ns, [300, 50, 50]);
        assert_eq!(snapshot.os_state[0], u32::from(b'X'));
        assert_eq!(
            merge_worker_readings(
                &mut snapshot,
                &source,
                [None, reading, None],
                &mut policy,
                &mut cpu
            ),
            Some(false)
        );
        snapshot.worker_start_ticks[1] = 2;
        assert_eq!(
            merge_worker_readings(&mut snapshot, &source, [reading; 3], &mut policy, &mut cpu),
            None
        );
    }
    #[test]
    fn manifest_rejects_missing_ids_and_changed_work() {
        let header = "id,phase,offset_ns,iterations_a,iterations_b,iterations_c\n";
        assert!(parse_manifest(&format!("{header}0,0,0,2,3,4\n1,1,10,4,2,3\n")).is_ok());
        for body in [
            "1,0,0,2,3,4\n",
            "0,0,0,2,3,4\n1,1,10,4,2,4\n",
            "0,0,0,2,3,4\n1,1,0,4,2,3\n",
        ] {
            assert!(parse_manifest(&format!("{header}{body}")).is_err());
        }
    }

    #[test]
    fn manifest_accepts_only_bounded_iterations_and_contiguous_phases() {
        let header = MANIFEST_FIELDS.join(",");
        assert!(parse_manifest(&format!(
            "{header}\r\n0,0,0,2,3,\"500000000\"\r\n1,1,1,500000000,2,3\r\n"
        ))
        .is_ok());
        for body in [
            "0,0,0,2,3,500000001\n",
            "0,2,0,2,3,4\n",
            "0,0,0,2,3,4\n1,2,1,2,3,4\n",
            "0,0,0,+2,3,4\n",
        ] {
            assert!(parse_manifest(&format!("{header}\n{body}")).is_err());
        }
    }
}

//! Feedback controller with independent observation-health and backend checks.
//! Publication freshness is not observation freshness. Missing/unhealthy input
//! produces an immediate equal output on the normal bounded cadence.
use bpos_ipc::{
    mono_ns, pin_current_thread, process_cpu_ns, process_identity, Snapshot, TelemetryMap,
    WeightPublisher, WeightVector, EQUAL_WEIGHT, MAX_CONTROLLER_INTERVAL_MS,
    MAX_OBSERVER_INTERVAL_MS, STAGES, TELEMETRY_PATH, WEIGHTS_PATH, WORKER_FINISHED,
};
use bpos_policy::{validate_static_weights, Mode, Policy};
use std::ffi::c_int;
use std::fs::{self, File};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};

static STOP: AtomicBool = AtomicBool::new(false);
const ESRCH: i32 = 3;
const NICE_EXIT_GRACE_NS: u64 = 2 * MAX_OBSERVER_INTERVAL_MS * 1_000_000;
const NICE_EXIT_POLL_MS: u64 = 20;
extern "C" fn stop_handler(_: c_int) {
    STOP.store(true, Ordering::Relaxed);
}
unsafe extern "C" {
    fn signal(signum: c_int, handler: extern "C" fn(c_int)) -> usize;
    fn getpriority(which: c_int, who: u32) -> c_int;
    fn setpriority(which: c_int, who: u32, priority: c_int) -> c_int;
    fn __errno_location() -> *mut c_int;
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum BackendKind {
    Dry,
    Bpos,
    Nice,
}
impl BackendKind {
    fn parse(value: &str) -> io::Result<Self> {
        match value {
            "dry" => Ok(Self::Dry),
            "bpos" => Ok(Self::Bpos),
            "nice" => Ok(Self::Nice),
            _ => Err(invalid("--backend must be dry, bpos, or nice")),
        }
    }
    fn label(self) -> &'static str {
        match self {
            Self::Dry => "dry",
            Self::Bpos => "bpos",
            Self::Nice => "nice",
        }
    }
}
struct Config {
    telemetry: PathBuf,
    output: PathBuf,
    mode: Mode,
    interval_ms: u64,
    frozen: [f64; 3],
    static_weights: [u32; 3],
    backend: BackendKind,
    max_seconds: u64,
    control_cpu: Option<usize>,
    observation_ttl_ms: u64,
}
fn invalid(e: impl std::fmt::Display) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, e.to_string())
}
fn config() -> io::Result<Config> {
    let mut c = Config {
        telemetry: TELEMETRY_PATH.into(),
        output: "results/weights.csv".into(),
        mode: Mode::Full,
        interval_ms: 20,
        frozen: [1.0, 1.0, 1.5],
        static_weights: [1000; 3],
        backend: BackendKind::Dry,
        max_seconds: 60,
        control_cpu: None,
        observation_ttl_ms: 250,
    };
    let mut args = std::env::args().skip(1);
    let mut backend_seen = None;
    while let Some(arg) = args.next() {
        if arg == "--help" {
            println!("Usage: bpos-controller [--telemetry FILE] [--mode equal|static|cost|frozen|full] [--static 1000,1000,1000] [--frozen 1,1,1.5] [--backend dry|bpos|nice] [--publish (legacy bpos)] [--control-cpu N] [--observation-ttl-ms 250] [--interval-ms 20] [--max-seconds 60] [--csv FILE]");
            std::process::exit(0);
        }
        if arg == "--publish" {
            if backend_seen.is_some_and(|b| b != BackendKind::Bpos) {
                return Err(invalid("conflicting backend arguments"));
            }
            backend_seen = Some(BackendKind::Bpos);
            c.backend = BackendKind::Bpos;
            continue;
        }
        let value = args
            .next()
            .ok_or_else(|| invalid(format!("missing value after {arg}")))?;
        match arg.as_str() {
            "--telemetry" => c.telemetry = value.into(),
            "--csv" => c.output = value.into(),
            "--mode" => c.mode = Mode::parse(&value).map_err(invalid)?,
            "--interval-ms" => c.interval_ms = value.parse().map_err(invalid)?,
            "--max-seconds" => c.max_seconds = value.parse().map_err(invalid)?,
            "--observation-ttl-ms" => c.observation_ttl_ms = value.parse().map_err(invalid)?,
            "--control-cpu" => c.control_cpu = Some(value.parse().map_err(invalid)?),
            "--backend" => {
                let kind = BackendKind::parse(&value)?;
                if backend_seen.is_some_and(|b| b != kind) {
                    return Err(invalid("conflicting backend arguments"));
                }
                c.backend = kind;
                backend_seen = Some(kind);
            }
            "--static" => {
                let values = value
                    .split(',')
                    .map(|v| v.parse::<u32>().map_err(invalid))
                    .collect::<io::Result<Vec<_>>>()?;
                c.static_weights = values
                    .try_into()
                    .map_err(|_| invalid("--static needs three integer weights"))?;
                validate_static_weights(c.static_weights).map_err(invalid)?;
            }
            "--frozen" => {
                let values = value
                    .split(',')
                    .map(|v| v.parse::<f64>().map_err(invalid))
                    .collect::<io::Result<Vec<_>>>()?;
                if values.len() != 3
                    || values
                        .iter()
                        .any(|v| !v.is_finite() || !(0.5..=2.0).contains(v))
                {
                    return Err(invalid(
                        "--frozen needs three finite multipliers in 0.5..=2",
                    ));
                }
                c.frozen.copy_from_slice(&values);
            }
            _ => return Err(invalid(format!("unknown option {arg}"))),
        }
    }
    if !(1..=MAX_CONTROLLER_INTERVAL_MS).contains(&c.interval_ms)
        || c.max_seconds == 0
        || !(1..=60_000).contains(&c.observation_ttl_ms)
    {
        return Err(invalid(
            "interval must be 1..10000 ms, observation TTL 1..60000 ms, max-seconds positive",
        ));
    }
    Ok(c)
}

// Copied from this guest's matching Ubuntu 7.0.0-43.43 kernel source,
// kernel/sched/core.c:sched_prio_to_weight. Index zero corresponds to nice -20.
// Desired weight 1000 is anchored to fair-class nice0 weight1024. Each stage
// selects the nearest table entry in log-weight distance. This preserves the
// scale near nice0 but only approximates normalized ratios: sched_ext and fair
// scheduling do not become equivalent by this conversion. Raising priority
// (including restoring a previously positive nice to0) may require privilege.
const NICE_WEIGHTS: [u32; 40] = [
    88761, 71755, 56483, 46273, 36291, 29154, 23254, 18705, 14949, 11916, 9548, 7620, 6100, 4904,
    3906, 3121, 2501, 1991, 1586, 1277, 1024, 820, 655, 526, 423, 335, 272, 215, 172, 137, 110, 87,
    70, 56, 45, 36, 29, 23, 18, 15,
];
fn weights_to_nice(weights: [u32; 3]) -> [i32; 3] {
    weights.map(|weight| {
        let target = (f64::from(weight.max(1)) * 1024.0 / 1000.0).ln();
        let mut best = 20usize;
        let mut distance = f64::INFINITY;
        for (index, actual) in NICE_WEIGHTS.iter().enumerate() {
            let error = (f64::from(*actual).ln() - target).abs();
            if error < distance {
                distance = error;
                best = index;
            }
        }
        best as i32 - 20
    })
}
fn read_nice(tid: u32) -> io::Result<i32> {
    // A legitimate nice value can be -1, so errno must distinguish failure.
    unsafe {
        *__errno_location() = 0;
        let value = getpriority(0, tid);
        let errno = *__errno_location();
        if errno != 0 {
            Err(io::Error::from_raw_os_error(errno))
        } else {
            Ok(value)
        }
    }
}
fn write_nice(tid: u32, value: i32) -> io::Result<()> {
    if unsafe { setpriority(0, tid, value) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}
fn source_identity(snapshot: &Snapshot) -> (u64, u32, u64) {
    (snapshot.run_id, snapshot.source_pid, snapshot.source_start_ticks)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct WorkerIdentity {
    tid: u32,
    start_ticks: u64,
}
impl WorkerIdentity {
    fn observed(snapshot: &Snapshot, stage: usize) -> Self {
        Self {
            tid: snapshot.worker_tids[stage],
            start_ticks: snapshot.worker_start_ticks[stage],
        }
    }

    fn live_start_ticks(self) -> io::Result<Option<u64>> {
        match process_identity(self.tid) {
            Ok((_, b'Z' | b'X' | b'x')) => Ok(None),
            Ok((start, _)) => Ok(Some(start)),
            Err(e) if e.kind() == io::ErrorKind::NotFound || e.raw_os_error() == Some(ESRCH) => {
                Ok(None)
            }
            Err(e) => Err(e),
        }
    }

    fn set_nice(self, requested: i32) -> io::Result<Option<i32>> {
        // setpriority addresses a TID. Check identity before changing it and
        // after readback, so a reused TID cannot produce a successful receipt.
        if self.live_start_ticks()? != Some(self.start_ticks) {
            return Ok(None);
        }
        let readback = match write_nice(self.tid, requested).and_then(|()| read_nice(self.tid)) {
            Err(e) if e.raw_os_error() != Some(ESRCH) => return Err(e),
            result => result,
        };
        match self.live_start_ticks()? {
            None => Ok(None),
            Some(start) if start != self.start_ticks => Err(io::Error::other(
                "worker identity changed during nice update",
            )),
            Some(_) => {
                let actual = readback?;
                if actual != requested {
                    return Err(io::Error::other("nice update readback mismatch"));
                }
                Ok(Some(actual))
            }
        }
    }
}

#[derive(Clone, Copy)]
struct PendingNiceExit {
    epoch: u32,
    source: (u64, u32, u64),
    worker: WorkerIdentity,
    observed_ns: u64,
    deadline_ns: u64,
}

fn unconfirmed_nice_exit() -> io::Error {
    io::Error::other("nice worker disappeared without a matching finished observation")
}

#[derive(Default)]
struct Applied {
    nice_requested: [Option<i32>; 3],
    nice_actual: [Option<i32>; 3],
    published: [Option<u32>; 3],
    map_update_ns: u64,
}
struct Backend {
    kind: BackendKind,
    map: Option<WeightPublisher>,
    members: [Option<WorkerIdentity>; 3],
    pending_nice_exits: [Option<PendingNiceExit>; STAGES],
    finished: bool,
}
impl Backend {
    fn new(kind: BackendKind) -> io::Result<Self> {
        Ok(Self {
            kind,
            map: if kind == BackendKind::Bpos {
                Some(WeightPublisher::open(WEIGHTS_PATH)?)
            } else {
                None
            },
            members: [None; 3],
            pending_nice_exits: [None; STAGES],
            finished: false,
        })
    }
    fn reset_workers(&mut self) -> io::Result<()> {
        let mut first_error = None;
        for member in &mut self.members {
            if let Some(worker) = *member {
                match worker.set_nice(0) {
                    Ok(_) => *member = None,
                    Err(e) => {
                        eprintln!(
                            "[bpos-controller] nice reset tid={} failed: {e}",
                            worker.tid
                        );
                        if first_error.is_none() {
                            first_error = Some(e);
                        }
                    }
                }
            }
        }
        if let Some(e) = first_error {
            Err(e)
        } else {
            Ok(())
        }
    }
    fn observe_nice_exits(&mut self, current: Option<&Snapshot>, now: u64) -> io::Result<()> {
        for (stage, pending) in self.pending_nice_exits.iter_mut().enumerate() {
            let Some(exit) = *pending else { continue };
            if let Some(snapshot) = current {
                if source_identity(snapshot) != exit.source {
                    return Err(io::Error::other("source changed while confirming a nice worker exit"));
                }
                if snapshot.healthy
                    && snapshot.observed_mono_ns > exit.observed_ns
                    && snapshot.observed_mono_ns <= now.min(exit.deadline_ns)
                    && snapshot.worker_state[stage] == WORKER_FINISHED
                    && WorkerIdentity::observed(snapshot, stage) == exit.worker
                {
                    eprintln!(
                        "[bpos-controller] nice_exit_confirmed epoch={} stage={stage} observed_mono_ns={}",
                        exit.epoch, snapshot.observed_mono_ns
                    );
                    *pending = None;
                    continue;
                }
            }
            if now >= exit.deadline_ns {
                return Err(unconfirmed_nice_exit());
            }
        }
        Ok(())
    }

    fn has_pending_nice_exits(&self) -> bool {
        self.pending_nice_exits.iter().any(Option::is_some)
    }

    fn apply(
        &mut self,
        weights: [u32; 3],
        epoch: u32,
        now: u64,
        trusted: Option<&Snapshot>,
    ) -> io::Result<Applied> {
        let mut result = Applied::default();
        match self.kind {
            BackendKind::Dry => {}
            BackendKind::Bpos => {
                let map = self.map.as_ref().expect("bpos map initialized");
                let vector = WeightVector {
                    epoch,
                    stage: weights,
                    updated_mono_ns: now,
                };
                let publish_begin = mono_ns();
                map.publish(vector)?;
                result.map_update_ns = mono_ns() - publish_begin;
                let actual = map.read()?;
                if actual.present != 1
                    || actual.value.epoch != epoch
                    || actual.value.stage != weights
                    || actual.value.updated_mono_ns != now
                {
                    return Err(io::Error::other(
                        "publication readback mismatch; possible competing writer",
                    ));
                }
                result.published = actual.value.stage.map(Some);
            }
            BackendKind::Nice => {
                if let Some(snapshot) = trusted {
                    let new_members = std::array::from_fn(|i| {
                        if snapshot.worker_state[i] == WORKER_FINISHED {
                            None
                        } else {
                            Some(WorkerIdentity::observed(snapshot, i))
                        }
                    });
                    if new_members != self.members {
                        self.reset_workers()?;
                        self.members = new_members;
                    }
                }
                let requested = weights_to_nice(weights);
                for (i, worker) in self.members.iter().enumerate() {
                    result.nice_requested[i] = Some(requested[i]);
                    if let Some(worker) = worker {
                        result.nice_actual[i] = worker.set_nice(requested[i])?;
                        if let Some(snapshot) = trusted.filter(|_| result.nice_actual[i].is_none()) {
                            // Wait for the observer on later ticks while
                            // continuing to refresh priorities for survivors.
                            self.pending_nice_exits[i].get_or_insert(PendingNiceExit {
                                epoch,
                                source: source_identity(snapshot),
                                worker: *worker,
                                observed_ns: snapshot.observed_mono_ns,
                                deadline_ns: now.saturating_add(NICE_EXIT_GRACE_NS),
                            });
                        }
                    }
                }
            }
        }
        Ok(result)
    }
    fn finish(&mut self, epoch: u32) -> io::Result<()> {
        if self.kind == BackendKind::Nice {
            self.reset_workers()?;
            if self.has_pending_nice_exits() {
                return Err(unconfirmed_nice_exit());
            }
        }
        if let Some(map) = &self.map {
            map.withdraw(epoch)?;
        }
        self.finished = true;
        eprintln!(
            "[bpos-controller] backend={} cleanup=ok epoch={epoch}",
            self.kind.label()
        );
        Ok(())
    }
}
impl Drop for Backend {
    fn drop(&mut self) {
        if !self.finished {
            if self.kind == BackendKind::Nice {
                if let Err(e) = self.reset_workers() {
                    eprintln!("[bpos-controller] shutdown restoration FAILED: {e}");
                }
            }
            if let Some(map) = &self.map {
                if let Err(e) = map.withdraw(0) {
                    eprintln!("[bpos-controller] withdrawal FAILED: {e}");
                }
            }
        }
    }
}

/// Pure snapshot checks. Process/worker identity checks are additional checks.
fn snapshot_health(snapshot: &Snapshot, now: u64, ttl_ns: u64) -> &'static str {
    if snapshot.run_id == 0 || snapshot.source_pid == 0 || snapshot.source_start_ticks == 0 {
        return "uninitialized";
    }
    if snapshot.observed_mono_ns == 0 {
        return "observation_missing";
    }
    if snapshot.observed_mono_ns > now {
        return "observation_future";
    }
    if now - snapshot.observed_mono_ns > ttl_ns {
        return "observation_expired";
    }
    if !snapshot.healthy {
        return "observation_unhealthy";
    }
    "healthy"
}
fn identity_health(snapshot: &Snapshot) -> &'static str {
    match process_identity(snapshot.source_pid) {
        Err(_) => return "source_missing",
        Ok((start, _)) if start != snapshot.source_start_ticks => return "source_reused",
        Ok((_, b'T' | b't' | b'Z' | b'X' | b'x')) => return "source_stopped",
        _ => {}
    }
    for i in 0..3 {
        if snapshot.worker_state[i] == WORKER_FINISHED {
            continue;
        }
        if snapshot.worker_tids[i] == 0 || snapshot.worker_start_ticks[i] == 0 {
            return "worker_unregistered";
        }
        if !PathBuf::from(format!(
            "/proc/{}/task/{}",
            snapshot.source_pid, snapshot.worker_tids[i]
        ))
        .exists()
        {
            return "worker_wrong_process";
        }
        match process_identity(snapshot.worker_tids[i]) {
            Err(_) => return "worker_missing",
            Ok((start, _)) if start != snapshot.worker_start_ticks[i] => return "worker_reused",
            Ok((_, b'T' | b't' | b'Z' | b'X' | b'x')) => return "worker_stopped",
            _ => {}
        }
    }
    "healthy"
}
#[derive(Clone)]
struct Tracking {
    identity: Option<(u64, u32, u64)>,
    baseline_count: [u64; 3],
    baseline_cpu: [u64; 3],
    last_count: [u64; 3],
    last_cpu: [u64; 3],
    last_observed: u64,
    policy: Policy,
}
impl Tracking {
    fn new(c: &Config) -> Self {
        let mut policy = Policy::new(c.mode);
        policy.frozen = c.frozen;
        policy.static_weights = c.static_weights;
        Self {
            identity: None,
            baseline_count: [0; 3],
            baseline_cpu: [0; 3],
            last_count: [0; 3],
            last_cpu: [0; 3],
            last_observed: 0,
            policy,
        }
    }
    fn output(&mut self, s: &Snapshot, now: u64, c: &Config) -> ([u32; 3], &'static str) {
        let identity = source_identity(s);
        let regressed = (0..3)
            .any(|i| s.count[i] < self.last_count[i] || s.compute_cpu_ns[i] < self.last_cpu[i])
            || s.observed_mono_ns < self.last_observed;
        if self.identity != Some(identity) || regressed {
            let reason = if self.identity == Some(identity) {
                "counter_reset"
            } else {
                "generation_reset"
            };
            *self = Self::new(c);
            self.identity = Some(identity);
            self.baseline_count = s.count;
            self.baseline_cpu = s.compute_cpu_ns;
            self.last_count = s.count;
            self.last_cpu = s.compute_cpu_ns;
            self.last_observed = s.observed_mono_ns;
            return ([1000; 3], reason);
        }
        self.last_count = s.count;
        self.last_cpu = s.compute_cpu_ns;
        self.last_observed = s.observed_mono_ns;
        let mut relative = *s;
        for i in 0..3 {
            relative.count[i] -= self.baseline_count[i];
            relative.compute_cpu_ns[i] -= self.baseline_cpu[i];
        }
        let fresh = relative.count.iter().all(|v| *v > 0);
        if !fresh {
            return ([1000; 3], "cold_start");
        }
        (self.policy.tick(&relative, now), "healthy")
    }
}
fn optional<T: std::fmt::Display>(value: Option<T>) -> String {
    value.map(|v| v.to_string()).unwrap_or_default()
}
fn open_current(
    telemetry: &mut Option<TelemetryMap>,
    path: &Path,
) -> (&'static str, Option<Snapshot>) {
    if let Some(map) = telemetry.as_ref() {
        if !map.is_current(path).unwrap_or(false) {
            *telemetry = None;
        }
    }
    if telemetry.is_none() {
        match TelemetryMap::open(path) {
            Ok(map) => *telemetry = Some(map),
            Err(e) => {
                return (
                    match e.kind() {
                        io::ErrorKind::NotFound => "mapping_missing",
                        io::ErrorKind::InvalidData => "mapping_invalid",
                        _ => "mapping_error",
                    },
                    None,
                )
            }
        }
    }
    let map = telemetry.as_ref().expect("mapping opened");
    match map.snapshot() {
        Ok(s) => {
            // Recheck after reading to reject a snapshot from an inode replaced
            // concurrently with this tick. Next tick opens the new generation.
            if map.is_current(path).unwrap_or(false) {
                ("healthy", Some(s))
            } else {
                *telemetry = None;
                ("mapping_changed", None)
            }
        }
        Err(e) => (
            if e.kind() == io::ErrorKind::WouldBlock {
                "snapshot_busy"
            } else {
                "snapshot_error"
            },
            None,
        ),
    }
}
fn run() -> io::Result<()> {
    let c = config()?;
    if let Some(cpu) = c.control_cpu {
        pin_current_thread(&[cpu])?;
    }
    for sig in [2, 15] {
        if unsafe { signal(sig, stop_handler) } == usize::MAX {
            return Err(io::Error::last_os_error());
        }
    }
    if let Some(parent) = c.output.parent().filter(|p| !p.as_os_str().is_empty()) {
        fs::create_dir_all(parent)?;
    }
    let mut csv = File::create_new(&c.output)?;
    writeln!(csv,"time_ns,epoch,backend,run_id,source_pid,health,observed_mono_ns,observation_age_ms,weight_a,weight_b,weight_c,queued_a,queued_b,queued_c,held_a,held_b,held_c,completed,sample_age_a_ms,sample_age_b_ms,sample_age_c_ms,update_begin_ns,update_end_ns,backend_update_us,map_update_us,backend_ok,published_a,published_b,published_c,requested_nice_a,requested_nice_b,requested_nice_c,actual_nice_a,actual_nice_b,actual_nice_c,controller_cpu_ns")?;
    let mut backend = Backend::new(c.backend)?;
    let mut telemetry = None;
    let mut tracking = Tracking::new(&c);
    let start = Instant::now();
    let start_cpu = process_cpu_ns();
    let mut next = Instant::now();
    let mut epoch = 0u32;
    let mut update_total_ns = 0u64;
    let mut terminal_run_id = None;
    let observation_ttl_ns = c.observation_ttl_ms * 1_000_000;
    eprintln!("[bpos-controller] mode={:?} backend={} interval_ms={} observation_ttl_ms={} static={:?} frozen={:?}",c.mode,c.backend.label(),c.interval_ms,c.observation_ttl_ms,c.static_weights,c.frozen);
    while start.elapsed() < Duration::from_secs(c.max_seconds) && !STOP.load(Ordering::Relaxed) {
        let (mut health, snapshot) = open_current(&mut telemetry, &c.telemetry);
        let mut now = mono_ns();
        let mut weights = [EQUAL_WEIGHT; STAGES];
        let mut trusted = None;
        let mut next_tracking = None;
        if let Some(s) = snapshot.as_ref() {
            health = snapshot_health(s, now, observation_ttl_ns);
            if health == "healthy" {
                health = identity_health(s);
            }
            if health == "healthy" {
                trusted = Some(s);
                if s.done {
                    health = "terminal";
                } else {
                    let mut candidate = tracking.clone();
                    (weights, health) = candidate.output(s, now, &c);
                    next_tracking = Some(candidate);
                }
            }
        }
        epoch = epoch
            .checked_add(1)
            .ok_or_else(|| io::Error::other("publication epoch overflow"))?;
        let exit_status = backend.observe_nice_exits(snapshot.as_ref(), mono_ns());
        let update_begin = mono_ns();
        if let Some(s) = trusted {
            // Identity checks and policy computation take time. Qualify the
            // observation again at the timestamp used for publication.
            now = update_begin;
            if now - s.observed_mono_ns > observation_ttl_ns {
                health = "observation_expired";
                weights = [EQUAL_WEIGHT; STAGES];
                trusted = None;
                next_tracking = None;
            }
        }
        let applied = exit_status.and_then(|()| backend.apply(weights, epoch, update_begin, trusted));
        let update_end = mono_ns();
        if let Some(candidate) = next_tracking {
            tracking = candidate;
        }
        let update_ns = update_end - update_begin;
        update_total_ns += update_ns;
        let values = applied.as_ref().ok();
        let empty = Snapshot::default();
        let s = snapshot.as_ref().unwrap_or(&empty);
        let age = if s.observed_mono_ns > 0 && s.observed_mono_ns <= now {
            (now - s.observed_mono_ns) as f64 / 1e6
        } else {
            f64::NAN
        };
        let ages = s.last_sample_ns.map(|v| {
            if v > 0 && v <= now {
                (now - v) as f64 / 1e6
            } else {
                f64::NAN
            }
        });
        let published =
            std::array::from_fn::<_, 3, _>(|i| optional(values.and_then(|v| v.published[i])));
        let requested =
            std::array::from_fn::<_, 3, _>(|i| optional(values.and_then(|v| v.nice_requested[i])));
        let actual =
            std::array::from_fn::<_, 3, _>(|i| optional(values.and_then(|v| v.nice_actual[i])));
        let update_us = update_ns as f64 / 1000.0;
        let map_update_us = values.map_or(0.0, |v| v.map_update_ns as f64 / 1000.0);
        let terminal = health == "terminal";
        writeln!(csv,"{now},{epoch},{},{},{},{health},{},{age:.6},{},{},{},{},{},{},{},{},{},{},{:.6},{:.6},{:.6},{update_begin},{update_end},{update_us:.6},{:.6},{},{},{},{},{},{},{},{},{},{},{}",
            c.backend.label(),s.run_id,s.source_pid,s.observed_mono_ns,weights[0],weights[1],weights[2],
            s.queued[0],s.queued[1],s.queued[2],s.held[0],s.held[1],s.held[2],s.completed,ages[0],ages[1],ages[2],
            map_update_us,u32::from(applied.is_ok()),
            published[0],published[1],published[2],requested[0],requested[1],requested[2],actual[0],actual[1],actual[2],process_cpu_ns()-start_cpu)?;
        csv.flush()?;
        applied?;
        if epoch % 50 == 1 || terminal {
            eprintln!(
                "[bpos-controller] epoch={epoch} health={health} weights={weights:?} run_id={}",
                s.run_id
            );
        }
        if terminal {
            terminal_run_id = Some(s.run_id);
            break;
        }
        // A long controller interval can repeatedly land between fresh
        // terminal samples. Retry while the producer is still publishing.
        let retry_terminal = s.done
            && health == "observation_expired"
            && now - s.observed_mono_ns <= 2 * MAX_OBSERVER_INTERVAL_MS * 1_000_000;
        let interval_ms = if retry_terminal {
            1
        } else if backend.has_pending_nice_exits() {
            c.interval_ms.min(NICE_EXIT_POLL_MS)
        } else {
            c.interval_ms
        };
        next += Duration::from_millis(interval_ms);
        let current = Instant::now();
        if next > current {
            // Long configured intervals must not postpone signal cleanup.
            while !STOP.load(Ordering::Relaxed) {
                let remaining = next.saturating_duration_since(Instant::now());
                if remaining.is_zero() {
                    break;
                }
                thread::sleep(remaining.min(Duration::from_millis(50)));
            }
        } else {
            next = current;
        }
    }
    backend.finish(epoch.wrapping_add(1))?;
    csv.flush()?;
    if let (Some(map), Some(run_id)) = (telemetry.as_ref(), terminal_run_id) {
        map.acknowledge_terminal(run_id);
    }
    eprintln!(
        "[bpos-controller] ticks={epoch} cpu_ms={:.3} total_update_us={:.3} csv={}",
        (process_cpu_ns() - start_cpu) as f64 / 1e6,
        update_total_ns as f64 / 1e3,
        c.output.display()
    );
    Ok(())
}
fn main() {
    if let Err(e) = run() {
        eprintln!("bpos-controller: {e}");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn healthy() -> Snapshot {
        Snapshot {
            run_id: 1,
            source_pid: 1,
            source_start_ticks: 1,
            healthy: true,
            observed_mono_ns: 1_000_000_000,
            ..Snapshot::default()
        }
    }
    fn cfg() -> Config {
        Config {
            telemetry: PathBuf::new(),
            output: PathBuf::new(),
            mode: Mode::Full,
            interval_ms: 20,
            frozen: [1.0, 1.0, 1.5],
            static_weights: [1500, 750, 750],
            backend: BackendKind::Dry,
            max_seconds: 1,
            control_cpu: None,
            observation_ttl_ms: 250,
        }
    }
    #[test]
    fn health_checks_observation_not_computation_age() {
        let mut s = healthy();
        s.last_sample_ns = [1; 3];
        assert_eq!(snapshot_health(&s, 1_250_000_000, 250_000_000), "healthy");
        assert_eq!(
            snapshot_health(&s, 1_250_000_001, 250_000_000),
            "observation_expired"
        );
        s.healthy = false;
        assert_eq!(
            snapshot_health(&s, 1_100_000_000, 250_000_000),
            "observation_unhealthy"
        );
    }
    #[test]
    fn zero_future_and_uninitialized_observations_are_rejected() {
        let mut s = healthy();
        s.observed_mono_ns = 0;
        assert_eq!(
            snapshot_health(&s, 1_000_000_000, 250_000_000),
            "observation_missing"
        );
        s.observed_mono_ns = 1_000_000_001;
        assert_eq!(
            snapshot_health(&s, 1_000_000_000, 250_000_000),
            "observation_future"
        );
        s.run_id = 0;
        assert_eq!(
            snapshot_health(&s, 1_000_000_000, 250_000_000),
            "uninitialized"
        );
    }
    #[test]
    fn nice_conversion_is_discrete_and_relative() {
        assert_eq!(weights_to_nice([1000; 3]), [0; 3]);
        let nice = weights_to_nice([1500, 750, 750]);
        assert!(nice[0] < nice[1]);
        assert_eq!(nice[1], nice[2]);
        let actual = nice.map(|n| f64::from(NICE_WEIGHTS[(n + 20) as usize]));
        let share = actual[0] / actual.iter().sum::<f64>();
        assert!((share - 0.5).abs() < 0.05);
        assert_eq!(
            weights_to_nice([750, 1500, 750]),
            [nice[1], nice[0], nice[2]]
        );
    }
    #[test]
    fn nice_conversion_is_monotonic_over_valid_range() {
        let mut last = 19;
        for weight in 150..=2700 {
            let next = weights_to_nice([weight; 3])[0];
            assert!(next <= last);
            last = next;
        }
    }
    #[test]
    fn restart_requires_new_samples_and_resets_static_output() {
        let mut c = cfg();
        c.mode = Mode::Static;
        let mut track = Tracking::new(&c);
        let mut s = healthy();
        s.count = [10; 3];
        s.compute_cpu_ns = [10_000_000; 3];
        assert_eq!(
            track.output(&s, 1_000_000_000, &c),
            ([1000; 3], "generation_reset")
        );
        assert_eq!(
            track.output(&s, 1_020_000_000, &c),
            ([1000; 3], "cold_start")
        );
        s.count = [11; 3];
        s.compute_cpu_ns = [11_000_000; 3];
        s.observed_mono_ns += 20_000_000;
        assert_eq!(
            track.output(&s, 1_040_000_000, &c),
            ([1500, 750, 750], "healthy")
        );
        s.run_id = 2;
        assert_eq!(
            track.output(&s, 1_060_000_000, &c),
            ([1000; 3], "generation_reset")
        );
    }
    #[test]
    fn counter_regression_resets_policy_without_underflow() {
        let c = cfg();
        let mut track = Tracking::new(&c);
        let mut s = healthy();
        s.count = [10; 3];
        s.compute_cpu_ns = [10_000; 3];
        track.output(&s, 1_000_000_000, &c);
        s.count[1] = 0;
        assert_eq!(
            track.output(&s, 1_020_000_000, &c),
            ([1000; 3], "counter_reset")
        );
    }
    #[test]
    fn healthy_idle_preserves_cost_estimates() {
        let c = cfg();
        let mut track = Tracking::new(&c);
        let mut s = healthy();
        track.output(&s, 1_000_000_000, &c);
        s.count = [1; 3];
        s.compute_cpu_ns = [2_000_000, 3_000_000, 4_000_000];
        s.observed_mono_ns += 20_000_000;
        track.output(&s, 1_020_000_000, &c);
        let costs = track.policy.costs();
        s.observed_mono_ns += 20_000_000;
        track.output(&s, 1_040_000_000, &c);
        assert_eq!(track.policy.costs(), costs);
    }
}

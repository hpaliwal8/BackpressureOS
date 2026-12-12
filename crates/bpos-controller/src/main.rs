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
    (
        snapshot.run_id,
        snapshot.source_pid,
        snapshot.source_start_ticks,
    )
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

struct ControlDecision<'a> {
    weights: [u32; STAGES],
    health: &'static str,
    trusted: Option<&'a Snapshot>,
    age_clock_ns: u64,
}

impl ControlDecision<'_> {
    fn recheck_age(&mut self, at: u64, ttl_ns: u64) {
        if let Some(snapshot) = self.trusted {
            self.age_clock_ns = at;
            if at - snapshot.observed_mono_ns > ttl_ns {
                self.weights = [EQUAL_WEIGHT; STAGES];
                self.health = "observation_expired";
                self.trusted = None;
            }
        }
    }

    fn publication_vector(
        &mut self,
        epoch: u32,
        backend_begin: u64,
        publish_begin: u64,
        ttl_ns: u64,
    ) -> WeightVector {
        self.recheck_age(publish_begin, ttl_ns);
        WeightVector {
            epoch,
            stage: self.weights,
            updated_mono_ns: backend_begin,
        }
    }
}

#[derive(Default)]
struct Applied {
    nice_requested: [Option<i32>; 3],
    nice_actual: [Option<i32>; 3],
    published: [Option<u32>; 3],
    map_publication: Option<(u64, u64)>,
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
    fn update_nice_members(
        &mut self,
        new_members: [Option<WorkerIdentity>; STAGES],
        mut set_nice: impl FnMut(WorkerIdentity, i32) -> io::Result<Option<i32>>,
    ) -> io::Result<()> {
        let mut first_error = None;
        for member in &mut self.members {
            let Some(worker) = *member else { continue };
            if new_members.contains(member) {
                continue;
            }
            match set_nice(worker, 0) {
                Ok(_) => *member = None,
                Err(e) => {
                    eprintln!(
                        "[bpos-controller] nice reset tid={} failed: {e}",
                        worker.tid
                    );
                    first_error.get_or_insert(e);
                }
            }
        }
        if let Some(e) = first_error {
            return Err(e);
        }
        self.members = new_members;
        Ok(())
    }
    fn observe_nice_exits(&mut self, current: Option<&Snapshot>, now: u64) -> io::Result<()> {
        for (stage, pending) in self.pending_nice_exits.iter_mut().enumerate() {
            let Some(exit) = *pending else { continue };
            if let Some(snapshot) = current {
                if source_identity(snapshot) != exit.source {
                    return Err(io::Error::other(
                        "source changed while confirming a nice worker exit",
                    ));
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
        decision: &mut ControlDecision<'_>,
        epoch: u32,
        now: u64,
        ttl_ns: u64,
    ) -> io::Result<Applied> {
        let mut result = Applied::default();
        match self.kind {
            BackendKind::Dry => {}
            BackendKind::Bpos => {
                let map = self.map.as_ref().expect("bpos map initialized");
                // Qualify at the lower bound of the map submission itself.
                // The wire timestamp stays anchored at backend entry.
                let publish_begin = mono_ns();
                let vector = decision.publication_vector(epoch, now, publish_begin, ttl_ns);
                map.publish(vector)?;
                result.map_publication = Some((publish_begin, mono_ns()));
                let actual = map.read()?;
                if actual.present != 1
                    || actual.value.epoch != epoch
                    || actual.value.stage != vector.stage
                    || actual.value.updated_mono_ns != now
                {
                    return Err(io::Error::other(
                        "publication readback mismatch; possible competing writer",
                    ));
                }
                result.published = actual.value.stage.map(Some);
            }
            BackendKind::Nice => {
                let trusted = decision.trusted;
                if let Some(snapshot) = trusted {
                    let new_members = std::array::from_fn(|i| {
                        if snapshot.worker_state[i] == WORKER_FINISHED {
                            None
                        } else {
                            Some(WorkerIdentity::observed(snapshot, i))
                        }
                    });
                    if new_members != self.members {
                        self.update_nice_members(new_members, WorkerIdentity::set_nice)?;
                    }
                }
                let requested = weights_to_nice(decision.weights);
                for (i, worker) in self.members.iter().enumerate() {
                    result.nice_requested[i] = Some(requested[i]);
                    if let Some(worker) = worker {
                        result.nice_actual[i] = worker.set_nice(requested[i])?;
                        if let Some(snapshot) = trusted.filter(|_| result.nice_actual[i].is_none())
                        {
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
            self.update_nice_members([None; STAGES], WorkerIdentity::set_nice)?;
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
                if let Err(e) = self.update_nice_members([None; STAGES], WorkerIdentity::set_nice) {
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
            self.policy.record_equal_output(now);
            return ([EQUAL_WEIGHT; STAGES], reason);
        }
        self.last_count = s.count;
        self.last_cpu = s.compute_cpu_ns;
        self.last_observed = s.observed_mono_ns;
        let mut relative = *s;
        for i in 0..3 {
            relative.count[i] -= self.baseline_count[i];
            relative.compute_cpu_ns[i] -= self.baseline_cpu[i];
        }
        // Feed each new stage delta to the estimator even while another
        // stage is still cold. Only the published output waits for readiness.
        let weights = self.policy.tick(&relative, now);
        let ready = match c.mode {
            Mode::Equal | Mode::Static => !relative.count.contains(&0),
            Mode::Cost | Mode::Frozen | Mode::Full => {
                self.policy.costs().iter().all(Option::is_some)
            }
        };
        if ready {
            (weights, "healthy")
        } else {
            self.policy.record_equal_output(now);
            ([EQUAL_WEIGHT; STAGES], "cold_start")
        }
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
    let mut csv_row = Vec::with_capacity(512);
    writeln!(csv,"time_ns,epoch,backend,run_id,source_pid,health,observed_mono_ns,observation_age_ms,weight_a,weight_b,weight_c,queued_a,queued_b,queued_c,held_a,held_b,held_c,completed,sample_age_a_ms,sample_age_b_ms,sample_age_c_ms,update_begin_ns,update_end_ns,backend_update_us,map_update_us,backend_ok,published_a,published_b,published_c,requested_nice_a,requested_nice_b,requested_nice_c,actual_nice_a,actual_nice_b,actual_nice_c,controller_cpu_ns,tick_start_ns,map_publish_begin_ns,map_publish_end_ns,estimator_ns")?;
    let mut backend = Backend::new(c.backend)?;
    let mut telemetry = None;
    let mut tracking = Tracking::new(&c);
    let start = Instant::now();
    let accounting_start_ns = mono_ns();
    let start_cpu = process_cpu_ns();
    let mut next = Instant::now();
    let mut epoch = 0u32;
    let mut update_total_ns = 0u64;
    let mut terminal_run_id = None;
    let observation_ttl_ns = c.observation_ttl_ms * 1_000_000;
    eprintln!("[bpos-controller] mode={:?} backend={} interval_ms={} observation_ttl_ms={} static={:?} frozen={:?}",c.mode,c.backend.label(),c.interval_ms,c.observation_ttl_ms,c.static_weights,c.frozen);
    while start.elapsed() < Duration::from_secs(c.max_seconds) && !STOP.load(Ordering::Relaxed) {
        let tick_start = mono_ns();
        let (mapping_health, snapshot) = open_current(&mut telemetry, &c.telemetry);
        let estimator_ns = mono_ns();
        let mut decision = ControlDecision {
            weights: [EQUAL_WEIGHT; STAGES],
            health: mapping_health,
            trusted: None,
            age_clock_ns: estimator_ns,
        };
        let mut next_tracking = None;
        if let Some(s) = snapshot.as_ref() {
            decision.health = snapshot_health(s, estimator_ns, observation_ttl_ns);
            if decision.health == "healthy" {
                decision.health = identity_health(s);
            }
            if decision.health == "healthy" {
                decision.trusted = Some(s);
                if s.done {
                    decision.health = "terminal";
                } else {
                    let mut candidate = tracking.clone();
                    (decision.weights, decision.health) = candidate.output(s, estimator_ns, &c);
                    next_tracking = Some(candidate);
                }
            }
        }
        epoch = epoch
            .checked_add(1)
            .ok_or_else(|| io::Error::other("publication epoch overflow"))?;
        let exit_status = backend.observe_nice_exits(snapshot.as_ref(), mono_ns());
        let update_begin = mono_ns();
        decision.recheck_age(update_begin, observation_ttl_ns);
        let applied = exit_status
            .and_then(|()| backend.apply(&mut decision, epoch, update_begin, observation_ttl_ns));
        let update_end = mono_ns();
        let ControlDecision {
            weights,
            health,
            trusted,
            age_clock_ns: now,
        } = decision;
        if let Ok(result) = &applied {
            if let Some(candidate) = next_tracking.filter(|_| trusted.is_some()) {
                tracking = candidate;
            }
            if health != "healthy" {
                // Recovery starts from the last equal output. A rejected
                // observation must never advance the estimator's counters.
                let equal_at = result
                    .map_publication
                    .map_or(update_begin, |(begin, _)| begin);
                tracking.policy.record_equal_output(equal_at);
            }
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
        let publication = values.and_then(|v| v.map_publication);
        let map_update_us = publication.map_or(0.0, |(begin, end)| (end - begin) as f64 / 1000.0);
        let publish_begin = optional(publication.map(|(begin, _)| begin));
        let publish_end = optional(publication.map(|(_, end)| end));
        let terminal = health == "terminal";
        csv_row.clear();
        writeln!(csv_row,"{now},{epoch},{},{},{},{health},{},{age:.6},{},{},{},{},{},{},{},{},{},{},{:.6},{:.6},{:.6},{update_begin},{update_end},{update_us:.6},{:.6},{},{},{},{},{},{},{},{},{},{},{},{tick_start},{publish_begin},{publish_end},{estimator_ns}",
            c.backend.label(),s.run_id,s.source_pid,s.observed_mono_ns,weights[0],weights[1],weights[2],
            s.queued[0],s.queued[1],s.queued[2],s.held[0],s.held[1],s.held[2],s.completed,ages[0],ages[1],ages[2],
            map_update_us,u32::from(applied.is_ok()),
            published[0],published[1],published[2],requested[0],requested[1],requested[2],actual[0],actual[1],actual[2],process_cpu_ns()-start_cpu)?;
        csv.write_all(&csv_row)?;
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
    csv.sync_data()?;
    if let (Some(map), Some(run_id)) = (telemetry.as_ref(), terminal_run_id) {
        map.acknowledge_terminal(run_id);
    }
    let cpu_ns = process_cpu_ns() - start_cpu;
    let wall_ns = mono_ns() - accounting_start_ns;
    eprintln!(
        "[bpos-controller] ticks={epoch} cpu_ms={:.3} total_update_us={:.3} cpu_ns={cpu_ns} wall_ns={wall_ns} csv={}",
        cpu_ns as f64 / 1e6,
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
    fn test_decision<'a>(
        weights: [u32; STAGES],
        health: &'static str,
        trusted: Option<&'a Snapshot>,
        at: u64,
    ) -> ControlDecision<'a> {
        ControlDecision {
            weights,
            health,
            trusted,
            age_clock_ns: at,
        }
    }
    #[test]
    fn bpf_submission_rechecks_age_and_preserves_wire_timestamp() {
        let snapshot = healthy();
        let ttl = 250_000_000;
        let deadline = snapshot.observed_mono_ns + ttl;
        let backend_begin = deadline - 1_000_000;
        for (health, output) in [
            ("healthy", [800, 1000, 1200]),
            ("terminal", [EQUAL_WEIGHT; STAGES]),
        ] {
            let mut decision = test_decision(output, health, Some(&snapshot), backend_begin);
            decision.recheck_age(backend_begin, ttl);
            let at_boundary = decision.publication_vector(42, backend_begin, deadline, ttl);
            assert_eq!(at_boundary.stage, output);
            assert_eq!(at_boundary.updated_mono_ns, backend_begin);
            assert_eq!(decision.health, health);
            assert!(decision.trusted.is_some());
            assert_eq!(decision.age_clock_ns, deadline);
            let expired = decision.publication_vector(43, backend_begin, deadline + 1, ttl);
            assert_eq!(expired.epoch, 43);
            assert_eq!(expired.updated_mono_ns, backend_begin);
            assert_eq!(expired.stage, [EQUAL_WEIGHT; STAGES]);
            assert_eq!(decision.health, "observation_expired");
            assert!(decision.trusted.is_none());
            assert_eq!(decision.age_clock_ns, deadline + 1);
        }
    }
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
        assert_eq!(weights_to_nice([800, 1000, 1200]), [1, 0, -1]);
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
    fn nice_membership_resets_only_departing_identities() {
        let [a, b, c, d] = [1, 2, 3, 4].map(|tid| WorkerIdentity {
            tid,
            start_ticks: 1,
        });
        let mut backend = Backend::new(BackendKind::Dry).unwrap();
        backend.members = [Some(a), Some(b), Some(c)];
        let mut calls = Vec::new();
        for (members, expected) in [
            ([None, Some(b), Some(c)], vec![a]),
            ([Some(b), None, Some(d)], vec![c]),
            ([None; STAGES], vec![b, d]),
        ] {
            calls.clear();
            backend
                .update_nice_members(members, |worker, priority| {
                    assert_eq!(priority, 0);
                    calls.push(worker);
                    Ok(Some(priority))
                })
                .unwrap();
            assert_eq!(backend.members, members);
            assert_eq!(calls, expected);
        }
    }

    #[test]
    fn failed_membership_reset_retains_ownership_for_cleanup() {
        let [a, b, c, d] = [1, 2, 3, 4].map(|tid| WorkerIdentity {
            tid,
            start_ticks: 1,
        });
        let mut backend = Backend::new(BackendKind::Dry).unwrap();
        backend.members = [Some(a), Some(b), Some(c)];
        let mut calls = Vec::new();
        let result = backend.update_nice_members([Some(d), Some(b), None], |worker, _| {
            calls.push(worker);
            if worker == a {
                Err(io::ErrorKind::PermissionDenied.into())
            } else {
                Ok(None) // c exited before reset.
            }
        });
        assert_eq!(result.unwrap_err().kind(), io::ErrorKind::PermissionDenied);
        assert_eq!(calls, [a, c]);
        assert_eq!(backend.members, [Some(a), Some(b), None]);
        calls.clear();
        backend
            .update_nice_members([None; STAGES], |worker, priority| {
                calls.push(worker);
                Ok(Some(priority))
            })
            .unwrap();
        assert_eq!(calls, [a, b]);
        assert_eq!(backend.members, [None; STAGES]);
    }

    #[test]
    fn pending_nice_exit_allows_fallback_ticks_before_confirmation() {
        let mut snapshot = healthy();
        snapshot.worker_tids[0] = u32::MAX;
        snapshot.worker_start_ticks[0] = 42;
        snapshot.worker_state = [2, WORKER_FINISHED, WORKER_FINISHED];
        let applied_at = snapshot.observed_mono_ns;
        let mut backend = Backend::new(BackendKind::Nice).unwrap();
        let applied = backend
            .apply(
                &mut test_decision([800, 1000, 1200], "healthy", Some(&snapshot), applied_at),
                1,
                applied_at,
                250_000_000,
            )
            .unwrap();
        assert_eq!(applied.nice_actual[0], None);
        assert!(backend.has_pending_nice_exits());

        let after_ttl = applied_at + 250_000_001;
        assert_eq!(
            snapshot_health(&snapshot, after_ttl, 250_000_000),
            "observation_expired"
        );
        backend
            .observe_nice_exits(Some(&snapshot), after_ttl)
            .unwrap();
        let fallback = backend
            .apply(
                &mut test_decision([1000; STAGES], "observation_expired", None, after_ttl),
                2,
                after_ttl,
                250_000_000,
            )
            .unwrap();
        assert_eq!(fallback.nice_requested, [Some(0); STAGES]);
        assert!(backend.has_pending_nice_exits());

        snapshot.worker_state[0] = WORKER_FINISHED;
        snapshot.observed_mono_ns = after_ttl + 1;
        snapshot.worker_start_ticks[0] += 1;
        backend
            .observe_nice_exits(Some(&snapshot), snapshot.observed_mono_ns)
            .unwrap();
        assert!(backend.has_pending_nice_exits());
        snapshot.worker_start_ticks[0] -= 1;
        backend
            .observe_nice_exits(Some(&snapshot), snapshot.observed_mono_ns + 1)
            .unwrap();
        assert!(!backend.has_pending_nice_exits());
        backend.finish(3).unwrap();
    }

    #[test]
    fn unconfirmed_nice_exit_fails_at_deadline_and_prevents_successful_finish() {
        let mut snapshot = healthy();
        snapshot.worker_tids[0] = u32::MAX;
        snapshot.worker_start_ticks[0] = 42;
        snapshot.worker_state = [2, WORKER_FINISHED, WORKER_FINISHED];
        let applied_at = snapshot.observed_mono_ns;
        let mut backend = Backend::new(BackendKind::Nice).unwrap();
        backend
            .apply(
                &mut test_decision([1000; STAGES], "healthy", Some(&snapshot), applied_at),
                1,
                applied_at,
                250_000_000,
            )
            .unwrap();
        let deadline = applied_at + NICE_EXIT_GRACE_NS;
        backend.observe_nice_exits(None, deadline - 1).unwrap();
        assert!(backend
            .observe_nice_exits(Some(&snapshot), deadline)
            .is_err());
        assert!(backend.finish(2).is_err());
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
    fn adaptive_startup_waits_for_an_accepted_delta_at_every_stage() {
        for mode in [
            Mode::Cost,
            Mode::Frozen,
            Mode::Full,
            Mode::Equal,
            Mode::Static,
        ] {
            let mut c = cfg();
            c.mode = mode;
            let mut tracking = Tracking::new(&c);
            let mut s = healthy();
            s.count = [10; STAGES];
            s.compute_cpu_ns = [1_000_000; STAGES];
            tracking.output(&s, s.observed_mono_ns, &c);
            s.observed_mono_ns += 20_000_000;
            s.count = [11; STAGES];
            s.compute_cpu_ns = [1_000_099, 1_500_000, 1_800_000];
            let decision = tracking.output(&s, s.observed_mono_ns, &c);
            match mode {
                Mode::Static => assert_eq!(decision, (c.static_weights, "healthy")),
                Mode::Equal => assert_eq!(decision, ([EQUAL_WEIGHT; STAGES], "healthy")),
                _ => {
                    assert_eq!(decision, ([EQUAL_WEIGHT; STAGES], "cold_start"));
                    assert_eq!(
                        tracking.policy.costs(),
                        [None, Some(500_000.0), Some(800_000.0)]
                    );
                    s.observed_mono_ns += 20_000_000;
                    s.count[0] += 1;
                    s.compute_cpu_ns[0] += 100;
                    assert_eq!(tracking.output(&s, s.observed_mono_ns, &c).1, "healthy");
                    assert_eq!(tracking.policy.costs()[0], Some(100.0));
                }
            }
        }
    }
    #[test]
    fn staggered_startup_preserves_per_stage_cost_history() {
        let c = cfg();
        let mut tracking = Tracking::new(&c);
        let mut s = healthy();
        tracking.output(&s, s.observed_mono_ns, &c);
        s.observed_mono_ns += 20_000_000;
        s.count = [1, 1, 0];
        s.compute_cpu_ns = [100_000, 400_000, 0];
        assert_eq!(
            tracking.output(&s, s.observed_mono_ns, &c),
            ([EQUAL_WEIGHT; STAGES], "cold_start")
        );
        assert_eq!(tracking.policy.costs()[0], Some(100_000.0));
        for _ in 0..9 {
            s.observed_mono_ns += 20_000_000;
            assert_eq!(tracking.output(&s, s.observed_mono_ns, &c).1, "cold_start");
        }
        s.observed_mono_ns += 20_000_000;
        s.count = [2, 2, 1];
        s.compute_cpu_ns = [1_000_000, 800_000, 400_000];
        assert_eq!(tracking.output(&s, s.observed_mono_ns, &c).1, "healthy");
        let expected = 900_000.0 - 800_000.0 * (-2.0_f64).exp();
        assert!((tracking.policy.costs()[0].unwrap() - expected).abs() < 1e-6);
    }
    #[test]
    fn first_adaptive_step_uses_elapsed_time_since_the_equal_baseline() {
        for (elapsed_ms, expected) in [(1, [1009, 996, 995]), (1000, [1950, 600, 450])] {
            let mut c = cfg();
            c.mode = Mode::Cost;
            let mut tracking = Tracking::new(&c);
            let mut s = healthy();
            tracking.output(&s, s.observed_mono_ns, &c);
            s.observed_mono_ns += elapsed_ms * 1_000_000;
            s.count = [1; STAGES];
            s.compute_cpu_ns = [600_000, 150_000, 100_000];
            assert_eq!(
                tracking.output(&s, s.observed_mono_ns, &c),
                (expected, "healthy")
            );
        }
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

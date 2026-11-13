//! Reproducible three-stage CPU pipeline. All requests are generated from a
//! fixed open-loop trace. Blocking bounded queues are identical across policies.
use bpos_ipc::{gettid, mono_ns, parse_cpus, pin_current_thread, set_sched_ext,
    thread_cpu_ns, BpfMapFile, Snapshot, StageEntry, TelemetryMap, TASKS_PATH, TELEMETRY_PATH};
use std::collections::VecDeque;
use std::fs::{self, File};
use std::io::{self, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::thread;
use std::time::Duration;

#[derive(Clone)]
struct Config {
    jobs: usize, capacity: usize, phase_jobs: usize, rate: f64, delay_ms: u64,
    worker_cpus: Vec<usize>, generator_cpu: Option<usize>,
    sched_ext: bool, csv: PathBuf, telemetry: PathBuf,
}
impl Default for Config {
    fn default() -> Self {
        Self { jobs: 360, capacity: 16, phase_jobs: 120, rate: 130.0,
            delay_ms: 1500, worker_cpus: Vec::new(), generator_cpu: None,
            sched_ext: false, csv: "results/requests.csv".into(), telemetry: TELEMETRY_PATH.into() }
    }
}
fn config() -> io::Result<Config> {
    let mut c = Config::default();
    let mut it = std::env::args().skip(1);
    while let Some(arg) = it.next() {
        let v = if arg == "--sched-ext" { c.sched_ext = true; continue; }
            else if arg == "--help" { println!("Usage: bpos-benchmark [--jobs N] [--rate JOBS_PER_S] [--phase-jobs N] [--capacity K] [--delay-ms N] [--worker-cpus 1,2] [--generator-cpu 0] [--sched-ext] [--csv FILE] [--telemetry /dev/shm/NAME]"); std::process::exit(0); }
            else { it.next().ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, format!("missing value for {arg}")))? };
        match arg.as_str() {
            "--jobs" => c.jobs = v.parse().map_err(invalid)?,
            "--rate" => c.rate = v.parse().map_err(invalid)?,
            "--capacity" => c.capacity = v.parse().map_err(invalid)?,
            "--phase-jobs" => c.phase_jobs = v.parse().map_err(invalid)?,
            "--delay-ms" => c.delay_ms = v.parse().map_err(invalid)?,
            "--worker-cpus" => c.worker_cpus = parse_cpus(&v)?,
            "--generator-cpu" => c.generator_cpu = Some(v.parse().map_err(invalid)?),
            "--csv" => c.csv = v.into(),
            "--telemetry" => c.telemetry = v.into(),
            _ => return Err(io::Error::new(io::ErrorKind::InvalidInput, format!("unknown option {arg}"))),
        }
    }
    if c.jobs == 0 || c.phase_jobs == 0 || c.capacity == 0 || !c.rate.is_finite() || c.rate <= 0.0 {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "jobs, phase-jobs, capacity, rate must be positive"));
    }
    Ok(c)
}
fn invalid<E: std::fmt::Display>(e: E) -> io::Error { io::Error::new(io::ErrorKind::InvalidInput, e.to_string()) }

struct Job { id: usize, phase: usize, intended_ns: u64, cpu_ms: [u32; 3], finish_ns: AtomicU64 }
struct Telemetry { map: TelemetryMap, inner: Mutex<Snapshot> }
impl Telemetry {
    fn new(map: TelemetryMap, cap: usize) -> Self {
        let snap = Snapshot { capacity: cap as u32, ..Snapshot::default() };
        map.publish(&snap);
        Self { map, inner: Mutex::new(snap) }
    }
    fn change(&self, f: impl FnOnce(&mut Snapshot)) {
        let mut guard = self.inner.lock().expect("telemetry mutex poisoned");
        f(&mut guard);
        self.map.publish(&guard);
    }
}
struct QueueInner { items: VecDeque<Arc<Job>>, closed: bool }
struct Queue { stage: usize, capacity: usize, inner: Mutex<QueueInner>, can_read: Condvar, can_write: Condvar, tel: Arc<Telemetry> }
impl Queue {
    fn new(stage: usize, capacity: usize, tel: Arc<Telemetry>) -> Self {
        Self { stage, capacity, tel, inner: Mutex::new(QueueInner { items: VecDeque::with_capacity(capacity), closed: false }),
            can_read: Condvar::new(), can_write: Condvar::new() }
    }
    fn push(&self, job: Arc<Job>, from_stage: Option<usize>) -> io::Result<()> {
        let mut guard = self.inner.lock().unwrap();
        while guard.items.len() == self.capacity && !guard.closed { guard = self.can_write.wait(guard).unwrap(); }
        if guard.closed { return Err(io::Error::new(io::ErrorKind::BrokenPipe, "queue closed")); }
        guard.items.push_back(job);
        self.tel.change(|s| {
            s.queued[self.stage] += 1;
            if let Some(from) = from_stage { s.held[from] = 0; }
        });
        self.can_read.notify_one();
        Ok(())
    }
    fn pop(&self) -> Option<Arc<Job>> {
        let mut guard = self.inner.lock().unwrap();
        while guard.items.is_empty() && !guard.closed { guard = self.can_read.wait(guard).unwrap(); }
        let job = guard.items.pop_front()?;
        self.tel.change(|s| { s.queued[self.stage] -= 1; s.held[self.stage] = 1; });
        self.can_write.notify_one();
        Some(job)
    }
    fn close(&self) {
        let mut guard = self.inner.lock().unwrap(); guard.closed = true;
        self.can_read.notify_all(); self.can_write.notify_all();
    }
}

struct ExtRegistration { tid: u32, fd: BpfMapFile }
impl ExtRegistration {
    fn enter(stage: usize) -> io::Result<Self> {
        let tid = gettid()?;
        let fd = BpfMapFile::from_pinned(TASKS_PATH)?;
        fd.update(&tid, &StageEntry { stage: stage as u32, reserved: 0 })?;
        if let Err(e) = set_sched_ext(true) {
            let _ = fd.delete(&tid);
            return Err(io::Error::new(e.kind(), format!("SCHED_EXT enrollment tid={tid}: {e}")));
        }
        eprintln!("[bpos-benchmark] registered stage={} tid={} SCHED_EXT", stage, tid);
        Ok(Self { tid, fd })
    }
}
impl Drop for ExtRegistration {
    fn drop(&mut self) { let _ = set_sched_ext(false); let _ = self.fd.delete(&self.tid); }
}

#[inline(never)]
fn cpu_burn(iterations: u64) {
    let mut value = 0x9e3779b97f4a7c15u64;
    for _ in 0..iterations {
        value ^= value << 7; value ^= value >> 9;
        value = value.wrapping_mul(0xd1342543de82ef95);
    }
    std::hint::black_box(value);
}
fn calibrate() -> f64 {
    cpu_burn(200_000);
    let start = thread_cpu_ns(); cpu_burn(3_000_000);
    let duration = thread_cpu_ns().saturating_sub(start).max(1);
    3_000_000.0 / duration as f64 // iterations / CPU nanosecond
}
fn spin_until(when: u64) {
    let now = mono_ns();
    if when > now { thread::sleep(Duration::from_nanos(when - now)); }
}
fn worker(stage: usize, queues: Vec<Arc<Queue>>, tel: Arc<Telemetry>, c: Config, iters_per_ns: f64) -> io::Result<()> {
    let run = || -> io::Result<()> {
        if !c.worker_cpus.is_empty() { pin_current_thread(&c.worker_cpus)?; }
        let _enrollment = if c.sched_ext { Some(ExtRegistration::enter(stage)?) } else { None };
        while let Some(job) = queues[stage].pop() {
            let operations_ns = job.cpu_ms[stage] as f64 * 1_000_000.0;
            let iterations = (operations_ns * iters_per_ns).round().clamp(1.0, 500_000_000.0) as u64;
            let start_cpu = thread_cpu_ns();
            cpu_burn(iterations);
            let cpu_elapsed = thread_cpu_ns() - start_cpu;
            let sample_time = mono_ns();
            // Publish measured computation cost before a potentially blocking output write.
            tel.change(|s| {
                s.count[stage] += 1;
                s.compute_cpu_ns[stage] += cpu_elapsed;
                s.last_sample_ns[stage] = sample_time;
            });
            if stage < 2 { queues[stage + 1].push(job, Some(stage))?; }
            else {
                job.finish_ns.store(mono_ns(), Ordering::Release);
                tel.change(|s| { s.held[stage] = 0; s.completed += 1; });
            }
        }
        Ok(())
    };
    let result = run();
    if result.is_err() { for q in &queues { q.close(); } }
    if stage < 2 { queues[stage + 1].close(); }
    result
}
fn save(jobs: &[Arc<Job>], path: &PathBuf) -> io::Result<()> {
    if let Some(dir) = path.parent().filter(|d| !d.as_os_str().is_empty()) { fs::create_dir_all(dir)?; }
    let mut f = File::create(path)?;
    writeln!(f, "id,phase,intended_ns,finished_ns,latency_ms,cost_a_ms,cost_b_ms,cost_c_ms")?;
    let mut latencies = Vec::with_capacity(jobs.len());
    let mut last = 0;
    for job in jobs {
        let finished = job.finish_ns.load(Ordering::Acquire);
        if finished <= job.intended_ns { return Err(io::Error::new(io::ErrorKind::Other, "incomplete request; do not report completed-only latency")); }
        let latency_ms = (finished - job.intended_ns) as f64 / 1e6;
        latencies.push(latency_ms);
        last = last.max(finished);
        writeln!(f, "{},{},{},{},{:.5},{},{},{}", job.id, job.phase, job.intended_ns, finished,
            latency_ms, job.cpu_ms[0], job.cpu_ms[1], job.cpu_ms[2])?;
    }
    latencies.sort_by(f64::total_cmp);
    let p = |q: f64| latencies[((latencies.len() - 1) as f64 * q) as usize];
    let mean = latencies.iter().sum::<f64>() / latencies.len() as f64;
    let runtime_s = (last - jobs[0].intended_ns) as f64 / 1e9;
    println!("completed={} avg_ms={:.3} p95_ms={:.3} p99_ms={:.3} jobs_per_s={:.1}",
        jobs.len(), mean, p(0.95), p(0.99), jobs.len() as f64 / runtime_s);
    println!("full-run unfinished-job area = {:.2} job*ms (sum of latencies); csv={}",
        latencies.iter().sum::<f64>(), path.display());
    Ok(())
}
fn run() -> io::Result<()> {
    let c = config()?;
    if c.capacity > u32::MAX as usize { return Err(invalid("capacity exceeds u32")); }
    let iters_per_ns = calibrate();
    eprintln!("[bpos-benchmark] calibration {:.4} iterations/CPU-ns", iters_per_ns);
    let map = TelemetryMap::create(&c.telemetry, c.capacity as u32)?;
    let tel = Arc::new(Telemetry::new(map, c.capacity));
    let queues: Vec<Arc<Queue>> = (0..3).map(|i| Arc::new(Queue::new(i, c.capacity, Arc::clone(&tel)))).collect();
    let mut threads = Vec::new();
    for stage in 0..3 {
        let q = queues.clone(); let t = Arc::clone(&tel); let conf = c.clone();
        threads.push(thread::spawn(move || worker(stage, q, t, conf, iters_per_ns)));
    }
    if let Some(cpu) = c.generator_cpu { pin_current_thread(&[cpu])?; }
    let costs = [[2,3,4], [4,2,3], [3,4,2]];
    let start_ns = mono_ns() + c.delay_ms * 1_000_000;
    let jobs: Vec<Arc<Job>> = (0..c.jobs).map(|id| {
        let phase = id / c.phase_jobs;
        Arc::new(Job { id, phase, intended_ns: start_ns + (id as f64 * 1e9 / c.rate) as u64,
            cpu_ms: costs[phase % 3], finish_ns: AtomicU64::new(0) })
    }).collect();
    let mut producer_result = Ok(());
    for job in &jobs {
        spin_until(job.intended_ns);
        tel.change(|s| s.offered += 1);
        if let Err(e) = queues[0].push(Arc::clone(job), None) { producer_result = Err(e); break; }
    }
    queues[0].close();
    let mut worker_error = None;
    for handle in threads {
        match handle.join() {
            Ok(Ok(())) => {},
            Ok(Err(e)) => { eprintln!("[bpos-benchmark] worker error: {e}"); worker_error = Some(e); },
            Err(_) => { worker_error = Some(io::Error::new(io::ErrorKind::Other, "worker panicked")); },
        }
    }
    tel.change(|s| s.done = true);
    let result = producer_result.and_then(|_| worker_error.map_or(Ok(()), Err)).and_then(|_| save(&jobs, &c.csv));
    // Allow the controller to read the terminal snapshot; it can keep a mapped fd after unlink.
    thread::sleep(Duration::from_millis(100));
    let _ = fs::remove_file(&c.telemetry);
    result
}
fn main() { if let Err(e) = run() { eprintln!("bpos-benchmark: {e}"); std::process::exit(1); } }

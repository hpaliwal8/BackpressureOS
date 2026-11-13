//! Rust feedback controller. Observes `/dev/shm` telemetry; optionally writes
//! one BPF weight-vector map value per tick. Dry-run requires no root/BPF.
use bpos_ipc::{mono_ns, process_cpu_ns, BpfMapFile, TelemetryMap, WeightVector, TELEMETRY_PATH, WEIGHTS_PATH};
use bpos_policy::{Mode, Policy};
use std::fs::{self, File};
use std::io::{self, Write};
use std::path::PathBuf;
use std::thread;
use std::time::{Duration, Instant};

struct Config {
    telemetry: PathBuf, output: PathBuf, mode: Mode,
    interval_ms: u64, frozen: [f64;3], publish: bool, max_seconds: u64,
}
fn invalid<E: std::fmt::Display>(e: E) -> io::Error { io::Error::new(io::ErrorKind::InvalidInput, e.to_string()) }
fn config() -> io::Result<Config> {
    let mut c = Config { telemetry: TELEMETRY_PATH.into(), output: "results/weights.csv".into(),
        mode: Mode::Full, interval_ms: 20, frozen: [1.0,1.0,1.5], publish: false, max_seconds: 60 };
    let mut it = std::env::args().skip(1);
    while let Some(arg) = it.next() {
        if arg == "--publish" { c.publish = true; continue; }
        if arg == "--help" {
            println!("Usage: bpos-controller [--telemetry /dev/shm/NAME] [--mode equal|cost|frozen|full] [--frozen 1,1,1.5] [--interval-ms 20] [--publish] [--max-seconds 60] [--csv results/weights.csv]");
            std::process::exit(0);
        }
        let v = it.next().ok_or_else(|| invalid(format!("missing value after {arg}")))?;
        match arg.as_str() {
            "--telemetry" => c.telemetry = v.into(),
            "--csv" => c.output = v.into(),
            "--mode" => c.mode = Mode::parse(&v).map_err(invalid)?,
            "--interval-ms" => c.interval_ms = v.parse().map_err(invalid)?,
            "--max-seconds" => c.max_seconds = v.parse().map_err(invalid)?,
            "--frozen" => {
                let numbers: Vec<f64> = v.split(',').map(|p| p.parse::<f64>().map_err(invalid)).collect::<Result<_,_>>()?;
                if numbers.len() != 3 || numbers.iter().any(|x| !x.is_finite() || *x <= 0.0) {
                    return Err(invalid("--frozen must contain three positive numbers"));
                }
                c.frozen.copy_from_slice(&numbers);
            }
            _ => return Err(invalid(format!("unknown option {arg}"))),
        }
    }
    if !(1..=10_000).contains(&c.interval_ms) || c.max_seconds == 0 {
        return Err(invalid("interval must be 1..10000 ms and max-seconds must be positive"));
    }
    Ok(c)
}
fn open_telemetry(path: &PathBuf) -> io::Result<TelemetryMap> {
    let deadline = Instant::now() + Duration::from_secs(10);
    loop {
        match TelemetryMap::open(path) {
            Ok(m) => return Ok(m),
            Err(e) if Instant::now() < deadline && matches!(e.kind(), io::ErrorKind::NotFound | io::ErrorKind::InvalidData) => {
                thread::sleep(Duration::from_millis(50));
            }
            Err(e) => return Err(e),
        }
    }
}
fn run() -> io::Result<()> {
    let c = config()?;
    let telemetry = open_telemetry(&c.telemetry)?;
    let map = if c.publish { Some(BpfMapFile::from_pinned(WEIGHTS_PATH)?) } else { None };
    let mut policy = Policy::new(c.mode);
    policy.frozen = c.frozen;
    if let Some(parent) = c.output.parent().filter(|d| !d.as_os_str().is_empty()) { fs::create_dir_all(parent)?; }
    let mut csv = File::create(&c.output)?;
    writeln!(csv,"time_ns,epoch,weight_a,weight_b,weight_c,queued_a,queued_b,queued_c,held_a,held_b,held_c,completed,sample_age_a_ms,sample_age_b_ms,sample_age_c_ms,map_update_us")?;
    eprintln!("[bpos-controller] mode={:?} interval={}ms map_publish={} ", c.mode, c.interval_ms, c.publish);
    let start = Instant::now();
    let start_cpu = process_cpu_ns();
    let mut next = Instant::now();
    let mut epoch: u32 = 0;
    let mut update_total_us = 0.0;
    while start.elapsed() < Duration::from_secs(c.max_seconds) {
        let snap = match telemetry.snapshot() {
            Ok(s) => s,
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => { thread::yield_now(); continue; },
            Err(e) => return Err(e),
        };
        let now = mono_ns();
        let weights = policy.tick(&snap, now);
        epoch = epoch.wrapping_add(1);
        let mut update_us = 0.0;
        if let Some(fd) = &map {
            let vector = WeightVector { epoch, stage: weights, updated_mono_ns: now };
            let begin = mono_ns();
            fd.update(&0u32, &vector)?;
            update_us = (mono_ns() - begin) as f64 / 1000.0;
            update_total_us += update_us;
        }
        let ages = snap.last_sample_ns.map(|sample| if sample > 0 && now >= sample { (now - sample) as f64 / 1e6 } else { f64::NAN });
        writeln!(csv,"{now},{epoch},{},{},{},{},{},{},{},{},{},{},{:.3},{:.3},{:.3},{update_us:.3}",
            weights[0],weights[1],weights[2], snap.queued[0],snap.queued[1],snap.queued[2],
            snap.held[0],snap.held[1],snap.held[2],snap.completed,ages[0],ages[1],ages[2])?;
        if epoch % 20 == 1 {
            eprintln!("[bpos-controller] epoch={} w={:?} completed={} map_us={:.2}",
                epoch, weights, snap.completed, update_us);
        }
        if snap.done { break; }
        next += Duration::from_millis(c.interval_ms);
        let current = Instant::now();
        if next > current { thread::sleep(next - current); } else { next = current; }
    }
    csv.flush()?;
    eprintln!("[bpos-controller] ticks={} cpu_ms={:.3} total_map_us={:.3} csv={}",
        epoch, (process_cpu_ns() - start_cpu) as f64 / 1e6, update_total_us, c.output.display());
    Ok(())
}
fn main() { if let Err(e) = run() { eprintln!("bpos-controller: {e}"); std::process::exit(1); } }

//! Loader with owned-pin cleanup and optional per-execution kernel diagnostics.
use bpos_ipc::{RunEvent, WeightState, WeightVector, EQUAL_WEIGHT, TASKS_PATH, WEIGHTS_PATH};
use libbpf_rs::{set_print, MapCore, MapFlags, ObjectBuilder, PrintLevel, RingBufferBuilder};
use std::cell::RefCell;
use std::error::Error;
use std::fs::{self, File};
use std::io::{BufWriter, Write};
use std::os::unix::ffi::OsStrExt;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

fn bytes<T: Sized>(v: &T) -> &[u8] {
    // Only called with fully initialized integer-only, padding-free ABI types.
    unsafe { std::slice::from_raw_parts((v as *const T).cast::<u8>(), std::mem::size_of::<T>()) }
}

/// Only paths pinned successfully by this instance are owned. Declared before
/// the struct_ops link, so error paths drop the link before removing pins.
#[derive(Default)]
struct Pins(Vec<&'static str>);
impl Drop for Pins {
    fn drop(&mut self) {
        for path in &self.0 {
            if let Err(e) = fs::remove_file(path) { eprintln!("bpos-loader: unpin {path}: {e}"); }
        }
    }
}
fn print_counters(obj: &libbpf_rs::Object) -> Result<(), Box<dyn Error>> {
    let map = obj.maps().find(|m| m.name().as_bytes() == b"counters").ok_or("counters missing")?;
    let mut values = [0u64; 9];
    for (id, value) in values.iter_mut().enumerate() {
        let raw = map.lookup(&(id as u32).to_ne_bytes(), MapFlags::ANY)?.ok_or("counter missing")?;
        *value = u64::from_ne_bytes(raw.as_slice().try_into()?);
    }
    println!("[bpos-loader] enqueue_callbacks={} running_callbacks={} dispatch_callbacks={} moved={} stopping_callbacks={} event_drops={} storage_failures={} bypass_running={} renewals={}",
        values[0], values[1], values[2], values[3], values[4], values[5], values[6], values[7], values[8]);
    Ok(())
}
fn run() -> Result<(), Box<dyn Error>> {
    let mut args = std::env::args().skip(1);
    let path = args.next().map(PathBuf::from).unwrap_or_else(|| "bpf/build/scx_bpos.bpf.o".into());
    let mut events_path = None;
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--events" => events_path = Some(PathBuf::from(args.next().ok_or("--events needs a path")?)),
            _ => return Err(format!("unknown loader argument: {arg}").into()),
        }
    }
    if !path.exists() { return Err(format!("BPF object missing: {}. Run make bpf.", path.display()).into()); }
    if fs::read_to_string("/sys/kernel/sched_ext/state")?.trim() != "disabled" {
        return Err("an existing sched_ext scheduler is active".into());
    }
    for name in [WEIGHTS_PATH, TASKS_PATH] {
        if PathBuf::from(name).try_exists()? {
            return Err(format!("existing pin {name}; investigate its owner first").into());
        }
    }
    let stopping = Arc::new(AtomicBool::new(false));
    let stopper = Arc::clone(&stopping);
    ctrlc::set_handler(move || stopper.store(true, Ordering::Relaxed))?;
    let mut writer = events_path.map(|p| File::create_new(p).map(BufWriter::new)).transpose()?;
    if let Some(csv) = &mut writer {
        writeln!(csv, "read_begin_ns,read_ns,start_ns,stop_ns,slice_ns,remaining_slice_ns,epoch,w_a,w_b,w_c,updated_mono_ns,tid,stage,cpu,effective_weight,reason,custom_enqueue,runnable,present,exec_start_ns,exec_stop_ns,vtime_before,vtime_after,renewed,resume_cpu_ns,resume_vtime_before")?;
    }
    let writer = RefCell::new(writer);
    let event_error = RefCell::new(None);
    let level = if std::env::var_os("BPOS_LIBBPF_DEBUG").is_some() { PrintLevel::Debug } else { PrintLevel::Warn };
    set_print(Some((level, |_, message| eprint!("{message}"))));
    let mut obj = ObjectBuilder::default().open_file(&path)?.load()?;
    let mut pins = Pins::default();
    let key = 0u32.to_ne_bytes();
    let initial = WeightState::new(WeightVector { epoch: 1, stage: [EQUAL_WEIGHT; 3], updated_mono_ns: 0 }, false);
    {
        let mut map = obj.maps_mut().find(|m| m.name().as_bytes() == b"stage_weights").ok_or("stage_weights missing")?;
        map.update(&key, bytes(&initial), MapFlags::LOCK)?;
        map.pin(WEIGHTS_PATH)?;
        pins.0.push(WEIGHTS_PATH);
        let mut map = obj.maps_mut().find(|m| m.name().as_bytes() == b"stage_by_tid").ok_or("stage_by_tid missing")?;
        map.pin(TASKS_PATH)?;
        pins.0.push(TASKS_PATH);
    }
    {
        let map = obj.maps().find(|m| m.name().as_bytes() == b"diagnostics").ok_or("diagnostics missing")?;
        map.update(&key, &u32::from(writer.borrow().is_some()).to_ne_bytes(), MapFlags::ANY)?;
    }
    let link = obj.maps_mut().find(|m| m.name().as_bytes() == b"bpos_ops")
        .ok_or("bpos_ops missing")?.attach_struct_ops()?;
    let events = obj.maps().find(|m| m.name().as_bytes() == b"run_events").ok_or("run_events missing")?;
    let mut builder = RingBufferBuilder::new();
    builder.add(&events, |raw| {
        let result = (|| -> Result<(), Box<dyn Error>> {
            let e = RunEvent::from_bytes(raw)?;
            if let Some(csv) = writer.borrow_mut().as_mut() {
                writeln!(csv, "{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{}",
                    e.read_begin_ns, e.read_ns, e.start_ns, e.stop_ns, e.slice_ns, e.remaining_slice_ns,
                    e.publication.epoch, e.publication.stage[0], e.publication.stage[1], e.publication.stage[2],
                    e.publication.updated_mono_ns, e.tid, e.stage, e.cpu, e.effective_weight, e.reason,
                    e.custom_enqueue, e.runnable, e.present, e.exec_start_ns, e.exec_stop_ns,
                    e.vtime_before, e.vtime_after, e.renewed, e.resume_cpu_ns, e.resume_vtime_before)?;
            }
            Ok(())
        })();
        if let Err(e) = result { *event_error.borrow_mut() = Some(e.to_string()); return -5; }
        0
    })?;
    let ring = builder.build()?;
    println!("BackpressureOS ATTACHED (partial SCHED_EXT), weight ABI v2 (BPF_F_LOCK), run event ABI v4 (renewals and resume accounting).");
    println!("Maps: {WEIGHTS_PATH}, {TASKS_PATH}");
    let mut last = Instant::now();
    while !stopping.load(Ordering::Relaxed) {
        if writer.borrow().is_some() {
            let ret = ring.poll_raw(Duration::from_millis(100));
            if ret < 0 && ret != -4 { return Err(format!("ring poll {ret}: {:?}", event_error.borrow()).into()); }
        } else { thread::sleep(Duration::from_millis(100)); }
        if last.elapsed() >= Duration::from_secs(1) {
            print_counters(&obj)?;
            last = Instant::now();
            if fs::read_to_string("/sys/kernel/sched_ext/state")?.trim() != "enabled" {
                return Err("scheduler detached unexpectedly".into());
            }
        }
    }
    drop(link);
    ring.consume()?;
    if let Some(csv) = writer.borrow_mut().as_mut() { csv.flush()?; }
    print_counters(&obj)?;
    drop(pins);
    println!("BackpressureOS unloaded");
    Ok(())
}
fn main() { if let Err(e) = run() { eprintln!("bpos-loader: {e}"); std::process::exit(1); } }

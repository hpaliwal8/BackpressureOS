//! Rust/libbpf-rs loader for the C/eBPF sched_ext implementation.
//! Requires root, bpffs, compatible Linux kernel and built BPF object.
use bpos_ipc::{EQUAL_WEIGHT, WeightVector, TASKS_PATH, WEIGHTS_PATH};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use libbpf_rs::{set_print, MapCore, MapFlags, ObjectBuilder, PrintLevel};
use std::error::Error;
use std::fs;
use std::os::unix::ffi::OsStrExt;
use std::path::PathBuf;
use std::thread;
use std::time::Duration;

fn bytes<T: Sized>(v: &T) -> &[u8] {
    // SAFETY: only called for repr(C), fully initialized PODs below.
    unsafe { std::slice::from_raw_parts((v as *const T).cast::<u8>(), std::mem::size_of::<T>()) }
}
fn run() -> Result<(), Box<dyn Error>> {
    let path = std::env::args().nth(1).map(PathBuf::from)
        .unwrap_or_else(|| "bpf/build/scx_bpos.bpf.o".into());
    if !path.exists() { return Err(format!("BPF object not found: {}. Run `make bpf` first.",path.display()).into()); }
    let mut builder = ObjectBuilder::default();
    let level = if std::env::var_os("BPOS_LIBBPF_DEBUG").is_some() {
        PrintLevel::Debug
    } else {
        PrintLevel::Warn
    };
    set_print(Some((level, |_, message| eprint!("{message}"))));
    let open = builder.open_file(&path)?;
    let mut obj = open.load()?;
    let key = 0u32.to_ne_bytes();
    let initial = WeightVector { epoch: 1, stage: [EQUAL_WEIGHT; 3], updated_mono_ns: 0 };
    // Pin and initialize maps before attaching. Unknown/stale weights mean equal weights.
    {
        let mut weights = obj.maps_mut().find(|m| m.name().as_bytes() == b"stage_weights")
            .ok_or("stage_weights BPF map missing")?;
        weights.update(&key, bytes(&initial), MapFlags::ANY)?;
        weights.pin(WEIGHTS_PATH)?;
    }
    {
        let mut tids = obj.maps_mut().find(|m| m.name().as_bytes() == b"stage_by_tid")
            .ok_or("stage_by_tid BPF map missing")?;
        tids.pin(TASKS_PATH)?;
    }
    let link = match (|| {
        let mut ops = obj.maps_mut().find(|m| m.name().as_bytes() == b"bpos_ops")
            .ok_or("bpos_ops struct_ops map missing")?;
        ops.attach_struct_ops().map_err(|e| -> Box<dyn Error> { Box::new(e) })
    })() {
        Ok(l) => l,
        Err(e) => { let _=fs::remove_file(WEIGHTS_PATH); let _=fs::remove_file(TASKS_PATH); return Err(e); }
    };
    println!("BackpressureOS ATTACHED (partial SCHED_EXT). Ctrl+C or stop this process to detach.");
    println!("Maps: {WEIGHTS_PATH}, {TASKS_PATH}");
    println!("Verify: cat /sys/kernel/sched_ext/state && cat /sys/kernel/sched_ext/root/ops");
    println!("Run: sudo cat /sys/kernel/tracing/trace_pipe  (look for BackpressureOS enqueue callback)");
    println!("Then run benchmark with --sched-ext to enroll only its three worker threads.");
    let stopping = Arc::new(AtomicBool::new(false));
    let stopper = Arc::clone(&stopping);
    ctrlc::set_handler(move || stopper.store(true, Ordering::Relaxed))?;
    while !stopping.load(Ordering::Relaxed) {
        thread::sleep(Duration::from_secs(1));
        let map = obj.maps().find(|m| m.name().as_bytes() == b"counters").ok_or("counters map missing")?;
        let counter = |id: u32| -> Result<u64, Box<dyn Error>> {
            let raw = map.lookup(&id.to_ne_bytes(), MapFlags::ANY)?.ok_or("counter lookup missing")?;
            if raw.len() != 8 { return Err("counter value must be u64".into()); }
            Ok(u64::from_ne_bytes(raw.as_slice().try_into()?))
        };
        println!("[bpos-loader] enqueue_callbacks={} running_callbacks={}", counter(0)?, counter(1)?);
    }
    drop(link); // detach the scheduler before unpinning maps
    let _ = fs::remove_file(WEIGHTS_PATH);
    let _ = fs::remove_file(TASKS_PATH);
    println!("BackpressureOS unloaded");
    Ok(())
}
fn main() { if let Err(e) = run() { eprintln!("bpos-loader: {e}"); std::process::exit(1); } }

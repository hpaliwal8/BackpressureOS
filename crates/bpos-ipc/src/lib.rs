//! Linux-only shared-memory telemetry and minimal BPF/syscall bindings.
//! No Rust external dependencies. The shared-memory ABI uses atomics so
//! cross-process observations never race with non-atomic Rust reads/writes.
#![cfg(target_os = "linux")]
use std::ffi::{c_int, c_long, c_void, CString};
use std::fs::{File, OpenOptions};
use std::io;
use std::mem::size_of;
use std::os::fd::{AsRawFd, FromRawFd};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::Path;
use std::ptr::NonNull;
use std::sync::atomic::{AtomicU32, AtomicU64, Ordering};

pub const STAGES: usize = 3;
pub const TELEMETRY_PATH: &str = "/dev/shm/backpressureos_telemetry";
pub const WEIGHTS_PATH: &str = "/sys/fs/bpf/bpos_stage_weights";
pub const TASKS_PATH: &str = "/sys/fs/bpf/bpos_stage_tids";
pub const TELEMETRY_MAGIC: u32 = 0x42504f53;
pub const ABI_VERSION: u32 = 3;
pub const WEIGHT_SCALE: u32 = 3000;
pub const EQUAL_WEIGHT: u32 = 1000;
pub const PUBLICATION_TTL_NS: u64 = 250_000_000;
pub const SCHED_EXT: i32 = 7;
pub const MAX_CONTROLLER_INTERVAL_MS: u64 = 10_000;
pub const MAX_OBSERVER_INTERVAL_MS: u64 = 1_000;
pub const WORKER_FINISHED: u32 = 4;

#[repr(C)]
#[derive(Debug, Clone, Copy, Default)]
pub struct WeightVector {
    pub epoch: u32,
    pub stage: [u32; STAGES],
    pub updated_mono_ns: u64,
}

/// Map ABI v2. `lock` mirrors the kernel's BTF bpf_spin_lock and is never
/// accessed directly by userspace. Every live update/lookup uses BPF_F_LOCK.
#[repr(C)]
#[derive(Debug, Clone, Copy, Default)]
pub struct WeightState {
    lock: u32,
    pub present: u32,
    pub value: WeightVector,
}
impl WeightState {
    pub fn new(value: WeightVector, present: bool) -> Self {
        Self {
            lock: 0,
            present: u32::from(present),
            value,
        }
    }
}

/// Exact copy of bpos_run_event. All fields are integers; no padding bytes.
#[repr(C)]
#[derive(Debug, Clone, Copy, Default)]
pub struct RunEvent {
    pub read_begin_ns: u64,
    pub read_ns: u64,
    pub start_ns: u64,
    pub stop_ns: u64,
    pub slice_ns: u64,
    pub remaining_slice_ns: u64,
    pub publication: WeightVector,
    pub tid: u32,
    pub stage: u32,
    pub cpu: u32,
    pub effective_weight: u32,
    pub reason: u32,
    pub custom_enqueue: u32,
    pub runnable: u32,
    pub present: u32,
    pub exec_start_ns: u64,
    pub exec_stop_ns: u64,
    pub vtime_before: u64,
    pub vtime_after: u64,
    pub renewed: u64,
    pub resume_cpu_ns: u64,
    pub resume_vtime_before: u64,
}
impl RunEvent {
    pub fn from_bytes(bytes: &[u8]) -> io::Result<Self> {
        if bytes.len() != size_of::<Self>() {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "run event ABI mismatch",
            ));
        }
        // SAFETY: checked size, no references/enums/padding, all bit patterns valid.
        Ok(unsafe { bytes.as_ptr().cast::<Self>().read_unaligned() })
    }
}

#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct StageEntry {
    pub stage: u32,
    pub reserved: u32,
}

#[derive(Debug, Clone, Copy, Default)]
pub struct Snapshot {
    pub capacity: u32,
    pub queued: [u32; STAGES],
    pub held: [u32; STAGES],
    pub count: [u64; STAGES],
    pub compute_cpu_ns: [u64; STAGES],
    pub last_sample_ns: [u64; STAGES],
    pub offered: u64,
    pub completed: u64,
    pub done: bool,
    pub run_id: u64,
    pub observed_mono_ns: u64,
    pub source_pid: u32,
    pub source_start_ticks: u64,
    pub healthy: bool,
    pub worker_tids: [u32; STAGES],
    pub worker_start_ticks: [u64; STAGES],
    pub worker_state: [u32; STAGES],
    pub os_state: [u32; STAGES],
    pub worker_cpu_ns: [u64; STAGES],
    pub runnable_delay_ns: [u64; STAGES],
    pub stage_phase: [u64; STAGES],
}

/// All fields that can be concurrently accessed are atomic; `seq` additionally
/// makes the full snapshot logically consistent. A single writer serializes
/// writes using an application-level mutex. All payload and sequence operations
/// are SeqCst: in their single total order, equal even surrounding sequence reads
/// exclude an intervening writer (assuming no 64-bit wrap). This deliberately
/// conservative protocol avoids relying on a second Acquire load as a read barrier.
#[repr(C)]
struct SharedTelemetry {
    magic: AtomicU32,
    version: AtomicU32,
    seq: AtomicU64,
    capacity: AtomicU32,
    queued: [AtomicU32; STAGES],
    held: [AtomicU32; STAGES],
    count: [AtomicU64; STAGES],
    compute_cpu_ns: [AtomicU64; STAGES],
    last_sample_ns: [AtomicU64; STAGES],
    offered: AtomicU64,
    completed: AtomicU64,
    done: AtomicU32,
    run_id: AtomicU64,
    observed_mono_ns: AtomicU64,
    source_pid: AtomicU32,
    source_start_ticks: AtomicU64,
    healthy: AtomicU32,
    worker_tids: [AtomicU32; STAGES],
    worker_start_ticks: [AtomicU64; STAGES],
    worker_state: [AtomicU32; STAGES],
    os_state: [AtomicU32; STAGES],
    worker_cpu_ns: [AtomicU64; STAGES],
    runnable_delay_ns: [AtomicU64; STAGES],
    stage_phase: [AtomicU64; STAGES],
    // Independent consumer acknowledgement; never part of the producer snapshot.
    terminal_ack: AtomicU64,
}

#[repr(C)]
struct Timespec {
    sec: c_long,
    nsec: c_long,
}
#[repr(C)]
struct SchedParam {
    priority: c_int,
}

unsafe extern "C" {
    fn mmap(
        addr: *mut c_void,
        length: usize,
        prot: c_int,
        flags: c_int,
        fd: c_int,
        offset: i64,
    ) -> *mut c_void;
    fn munmap(addr: *mut c_void, length: usize) -> c_int;
    fn clock_gettime(id: c_int, ts: *mut Timespec) -> c_int;
    fn syscall(number: c_long, ...) -> c_long;
    fn sched_setscheduler(pid: c_int, policy: c_int, param: *const SchedParam) -> c_int;
    fn sched_setaffinity(pid: c_int, cpusetsize: usize, mask: *const u8) -> c_int;
}

pub fn clock_ns(clock: i32) -> io::Result<u64> {
    let mut ts = Timespec { sec: 0, nsec: 0 };
    if unsafe { clock_gettime(clock, &mut ts) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(ts.sec as u64 * 1_000_000_000 + ts.nsec as u64)
}
pub fn mono_ns() -> u64 {
    clock_ns(1).expect("CLOCK_MONOTONIC unavailable")
}
pub fn thread_cpu_ns() -> u64 {
    clock_ns(3).expect("CLOCK_THREAD_CPUTIME_ID unavailable")
}
pub fn process_cpu_ns() -> u64 {
    clock_ns(2).expect("CLOCK_PROCESS_CPUTIME_ID unavailable")
}

/// File-backed POSIX shared memory. Keep the file alive while any controller
/// may be reading it; the benchmark removes its pathname when finished.
pub struct TelemetryMap {
    _file: File,
    ptr: NonNull<SharedTelemetry>,
}
// SAFETY: the pointed-to state contains atomics only; the producer serializes
// multi-field writes with a mutex, while readers use the sequence counter.
unsafe impl Send for TelemetryMap {}
unsafe impl Sync for TelemetryMap {}

impl TelemetryMap {
    pub fn acknowledge_terminal(&self, run_id: u64) {
        self.state().terminal_ack.store(run_id, Ordering::SeqCst);
    }
    pub fn terminal_acknowledged(&self, run_id: u64) -> bool {
        run_id != 0 && self.state().terminal_ack.load(Ordering::SeqCst) == run_id
    }
    pub fn create<P: AsRef<Path>>(path: P, capacity: u32) -> io::Result<Self> {
        let file = OpenOptions::new()
            .create_new(true)
            .read(true)
            .write(true)
            .mode(0o600)
            .open(path)?;
        file.set_len(size_of::<SharedTelemetry>() as u64)?;
        let result = Self::map(file)?;
        // New file pages are zero-filled. Never non-atomically overwrite a
        // mapping that a concurrent opener might already be inspecting.
        let s = result.state();
        s.capacity.store(capacity, Ordering::SeqCst);
        s.version.store(ABI_VERSION, Ordering::SeqCst);
        s.magic.store(TELEMETRY_MAGIC, Ordering::SeqCst);
        Ok(result)
    }
    pub fn open<P: AsRef<Path>>(path: P) -> io::Result<Self> {
        let file = OpenOptions::new().read(true).write(true).open(path)?;
        if file.metadata()?.len() != size_of::<SharedTelemetry>() as u64 {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "telemetry size mismatch",
            ));
        }
        let result = Self::map(file)?;
        let s = result.state();
        if s.magic.load(Ordering::SeqCst) != TELEMETRY_MAGIC
            || s.version.load(Ordering::SeqCst) != ABI_VERSION
        {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "telemetry ABI mismatch or not initialized",
            ));
        }
        Ok(result)
    }
    fn map(file: File) -> io::Result<Self> {
        let addr = unsafe {
            mmap(
                std::ptr::null_mut(),
                size_of::<SharedTelemetry>(),
                3,
                1,
                file.as_raw_fd(),
                0,
            )
        };
        if addr as isize == -1 {
            return Err(io::Error::last_os_error());
        }
        let ptr = NonNull::new(addr.cast::<SharedTelemetry>()).expect("mmap returned null");
        Ok(Self { _file: file, ptr })
    }
    /// A recreated pathname never makes an old mapped inode current again.
    pub fn is_current<P: AsRef<Path>>(&self, path: P) -> io::Result<bool> {
        let a = self._file.metadata()?;
        let b = std::fs::metadata(path)?;
        Ok(a.dev() == b.dev() && a.ino() == b.ino())
    }
    fn state(&self) -> &SharedTelemetry {
        unsafe { self.ptr.as_ref() }
    }

    /// Call under the benchmark's telemetry mutex: exactly one writer.
    pub fn publish(&self, snap: &Snapshot) {
        let s = self.state();
        s.seq.fetch_add(1, Ordering::SeqCst); // odd = write in progress
        s.capacity.store(snap.capacity, Ordering::SeqCst);
        for i in 0..STAGES {
            s.queued[i].store(snap.queued[i], Ordering::SeqCst);
            s.held[i].store(snap.held[i], Ordering::SeqCst);
            s.count[i].store(snap.count[i], Ordering::SeqCst);
            s.compute_cpu_ns[i].store(snap.compute_cpu_ns[i], Ordering::SeqCst);
            s.last_sample_ns[i].store(snap.last_sample_ns[i], Ordering::SeqCst);
        }
        s.offered.store(snap.offered, Ordering::SeqCst);
        s.completed.store(snap.completed, Ordering::SeqCst);
        s.done.store(snap.done as u32, Ordering::SeqCst);
        s.run_id.store(snap.run_id, Ordering::SeqCst);
        s.observed_mono_ns
            .store(snap.observed_mono_ns, Ordering::SeqCst);
        s.source_pid.store(snap.source_pid, Ordering::SeqCst);
        s.source_start_ticks
            .store(snap.source_start_ticks, Ordering::SeqCst);
        s.healthy.store(snap.healthy as u32, Ordering::SeqCst);
        for i in 0..STAGES {
            s.worker_tids[i].store(snap.worker_tids[i], Ordering::SeqCst);
        }
        for i in 0..STAGES {
            s.worker_start_ticks[i].store(snap.worker_start_ticks[i], Ordering::SeqCst);
        }
        for i in 0..STAGES {
            s.worker_state[i].store(snap.worker_state[i], Ordering::SeqCst);
        }
        for i in 0..STAGES {
            s.os_state[i].store(snap.os_state[i], Ordering::SeqCst);
        }
        for i in 0..STAGES {
            s.worker_cpu_ns[i].store(snap.worker_cpu_ns[i], Ordering::SeqCst);
        }
        for i in 0..STAGES {
            s.runnable_delay_ns[i].store(snap.runnable_delay_ns[i], Ordering::SeqCst);
        }
        for i in 0..STAGES {
            s.stage_phase[i].store(snap.stage_phase[i], Ordering::SeqCst);
        }
        s.seq.fetch_add(1, Ordering::SeqCst); // even = complete
    }
    pub fn snapshot(&self) -> io::Result<Snapshot> {
        let s = self.state();
        for _ in 0..500 {
            let first = s.seq.load(Ordering::SeqCst);
            if first & 1 != 0 {
                std::hint::spin_loop();
                continue;
            }
            let mut snap = Snapshot {
                capacity: s.capacity.load(Ordering::SeqCst),
                ..Snapshot::default()
            };
            for i in 0..STAGES {
                snap.queued[i] = s.queued[i].load(Ordering::SeqCst);
                snap.held[i] = s.held[i].load(Ordering::SeqCst);
                snap.count[i] = s.count[i].load(Ordering::SeqCst);
                snap.compute_cpu_ns[i] = s.compute_cpu_ns[i].load(Ordering::SeqCst);
                snap.last_sample_ns[i] = s.last_sample_ns[i].load(Ordering::SeqCst);
            }
            snap.offered = s.offered.load(Ordering::SeqCst);
            snap.completed = s.completed.load(Ordering::SeqCst);
            snap.done = s.done.load(Ordering::SeqCst) != 0;
            snap.run_id = s.run_id.load(Ordering::SeqCst);
            snap.observed_mono_ns = s.observed_mono_ns.load(Ordering::SeqCst);
            snap.source_pid = s.source_pid.load(Ordering::SeqCst);
            snap.source_start_ticks = s.source_start_ticks.load(Ordering::SeqCst);
            snap.healthy = s.healthy.load(Ordering::SeqCst) != 0;
            for i in 0..STAGES {
                snap.worker_tids[i] = s.worker_tids[i].load(Ordering::SeqCst);
            }
            for i in 0..STAGES {
                snap.worker_start_ticks[i] = s.worker_start_ticks[i].load(Ordering::SeqCst);
            }
            for i in 0..STAGES {
                snap.worker_state[i] = s.worker_state[i].load(Ordering::SeqCst);
            }
            for i in 0..STAGES {
                snap.os_state[i] = s.os_state[i].load(Ordering::SeqCst);
            }
            for i in 0..STAGES {
                snap.worker_cpu_ns[i] = s.worker_cpu_ns[i].load(Ordering::SeqCst);
            }
            for i in 0..STAGES {
                snap.runnable_delay_ns[i] = s.runnable_delay_ns[i].load(Ordering::SeqCst);
            }
            for i in 0..STAGES {
                snap.stage_phase[i] = s.stage_phase[i].load(Ordering::SeqCst);
            }
            if first == s.seq.load(Ordering::SeqCst) {
                return Ok(snap);
            }
        }
        Err(io::Error::new(
            io::ErrorKind::WouldBlock,
            "unstable telemetry snapshot",
        ))
    }
}
impl Drop for TelemetryMap {
    fn drop(&mut self) {
        unsafe {
            munmap(self.ptr.as_ptr().cast(), size_of::<SharedTelemetry>());
        }
    }
}

/// Linux /proc identity and scheduler accounting, sampled independently of
/// application counters. start_ticks protects against PID/TID reuse.
#[derive(Debug, Clone, Copy)]
pub struct ThreadObservation {
    pub state: u8,
    pub start_ticks: u64,
    pub cpu_ns: u64,
    pub runnable_delay_ns: u64,
    pub cpu: i32,
    pub policy: i32,
}
fn stat_fields(path: &str) -> io::Result<Vec<String>> {
    let text = std::fs::read_to_string(path)?;
    Ok(text
        .rsplit_once(')')
        .ok_or_else(|| io::Error::other("invalid /proc stat"))?
        .1
        .split_whitespace()
        .map(str::to_owned)
        .collect())
}
pub fn process_identity(pid: u32) -> io::Result<(u64, u8)> {
    let f = stat_fields(&format!("/proc/{pid}/stat"))?;
    if f.len() < 20 {
        return Err(io::Error::other("short /proc stat"));
    }
    Ok((f[19].parse().map_err(io::Error::other)?, f[0].as_bytes()[0]))
}
pub fn thread_observation(pid: u32, tid: u32) -> io::Result<ThreadObservation> {
    let base = format!("/proc/{pid}/task/{tid}");
    let f = stat_fields(&format!("{base}/stat"))?;
    if f.len() < 39 {
        return Err(io::Error::other("short thread stat"));
    }
    let accounting = std::fs::read_to_string(format!("{base}/schedstat"))?;
    let a: Vec<u64> = accounting
        .split_whitespace()
        .map(str::parse)
        .collect::<Result<_, _>>()
        .map_err(io::Error::other)?;
    if a.len() < 2 {
        return Err(io::Error::other("short schedstat"));
    }
    Ok(ThreadObservation {
        state: f[0].as_bytes()[0],
        start_ticks: f[19].parse().map_err(io::Error::other)?,
        cpu_ns: a[0],
        runnable_delay_ns: a[1],
        cpu: f[36].parse().map_err(io::Error::other)?,
        policy: f[38].parse().map_err(io::Error::other)?,
    })
}

/// Current thread's kernel TID without architecture-specific syscall constants.
pub fn gettid() -> io::Result<u32> {
    let link = std::fs::read_link("/proc/thread-self")?;
    let tid = link.file_name().and_then(|n| n.to_str()).ok_or_else(|| {
        io::Error::new(io::ErrorKind::InvalidData, "unexpected /proc/thread-self")
    })?;
    tid.parse::<u32>()
        .map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))
}
pub fn pin_current_thread(cpus: &[usize]) -> io::Result<()> {
    let mut bits = [0u8; 128]; // supports CPU indices 0..1023
    if cpus.is_empty() || cpus.iter().any(|&cpu| cpu >= bits.len() * 8) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "invalid CPU affinity list",
        ));
    }
    for &cpu in cpus {
        bits[cpu / 8] |= 1 << (cpu % 8);
    }
    if unsafe { sched_setaffinity(0, bits.len(), bits.as_ptr()) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}
pub fn parse_cpus(s: &str) -> io::Result<Vec<usize>> {
    let values = s
        .split(',')
        .map(|x| x.trim().parse::<usize>())
        .collect::<Result<Vec<_>, _>>()
        .map_err(|e| io::Error::new(io::ErrorKind::InvalidInput, e))?;
    if values.is_empty() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "empty CPU list",
        ));
    }
    Ok(values)
}
pub fn set_sched_ext(enable: bool) -> io::Result<()> {
    let param = SchedParam { priority: 0 };
    let policy = if enable { SCHED_EXT } else { 0 };
    if unsafe { sched_setscheduler(0, policy, &param) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

#[cfg(target_arch = "x86_64")]
const SYS_BPF: c_long = 321;
#[cfg(target_arch = "aarch64")]
const SYS_BPF: c_long = 280;
#[cfg(not(any(target_arch = "x86_64", target_arch = "aarch64")))]
compile_error!("BPF syscall ABI currently supports only x86_64 and aarch64");
const BPF_MAP_UPDATE_ELEM: c_long = 2;
const BPF_MAP_LOOKUP_ELEM: c_long = 1;
const BPF_MAP_DELETE_ELEM: c_long = 3;
const BPF_OBJ_GET: c_long = 7;
const BPF_OBJ_GET_INFO_BY_FD: c_long = 15;
const BPF_F_LOCK: u64 = 4;

#[repr(C)]
#[derive(Default)]
struct BpfAttrMap {
    map_fd: u32,
    pad: u32,
    key: u64,
    value: u64,
    flags: u64,
}
#[repr(C)]
#[derive(Default)]
struct BpfAttrObject {
    pathname: u64,
    bpf_fd: u32,
    file_flags: u32,
    path_fd: i32,
    pad: u32,
}
#[repr(C)]
struct BpfAttrInfo {
    bpf_fd: u32,
    info_len: u32,
    info: u64,
}
/// Stable prefix; the kernel supports truncated info buffers.
#[repr(C)]
#[derive(Default, Clone, Copy)]
struct BpfMapInfo {
    map_type: u32,
    id: u32,
    key_size: u32,
    value_size: u32,
    max_entries: u32,
    map_flags: u32,
}
fn bpf_call(cmd: c_long, arg: *const c_void, size: usize) -> io::Result<c_int> {
    let ret = unsafe { syscall(SYS_BPF, cmd, arg, size) };
    if ret < 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(ret as c_int)
    }
}

pub struct BpfMapFile(File, BpfMapInfo);
impl BpfMapFile {
    pub fn from_pinned(path: &str) -> io::Result<Self> {
        let c = CString::new(path).map_err(|e| io::Error::new(io::ErrorKind::InvalidInput, e))?;
        let arg = BpfAttrObject {
            pathname: c.as_ptr() as u64,
            ..BpfAttrObject::default()
        };
        let fd = bpf_call(
            BPF_OBJ_GET,
            (&arg as *const BpfAttrObject).cast(),
            size_of::<BpfAttrObject>(),
        )?;
        // SAFETY: SYS_bpf returns a new owned file descriptor on success.
        let file = unsafe { File::from_raw_fd(fd) };
        let mut info = BpfMapInfo::default();
        let attr = BpfAttrInfo {
            bpf_fd: fd as u32,
            info_len: size_of::<BpfMapInfo>() as u32,
            info: (&mut info as *mut BpfMapInfo) as u64,
        };
        bpf_call(
            BPF_OBJ_GET_INFO_BY_FD,
            (&attr as *const BpfAttrInfo).cast(),
            size_of::<BpfAttrInfo>(),
        )?;
        // Per-CPU maps use larger syscall buffers than value_size. This minimal
        // API supports only the ordinary hash/array maps used by this project.
        if !matches!(info.map_type, 1 | 2) {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "unsupported BPF map type",
            ));
        }
        Ok(Self(file, info))
    }
    pub fn update<K: Sized, V: Sized>(&self, key: &K, value: &V) -> io::Result<()> {
        self.update_flags(key, value, 0)
    }
    fn update_flags<K: Sized, V: Sized>(&self, key: &K, value: &V, flags: u64) -> io::Result<()> {
        if size_of::<K>() != self.1.key_size as usize
            || size_of::<V>() != self.1.value_size as usize
        {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "BPF map update ABI mismatch",
            ));
        }
        let attr = BpfAttrMap {
            map_fd: self.0.as_raw_fd() as u32,
            key: (key as *const K) as u64,
            value: (value as *const V) as u64,
            flags,
            ..BpfAttrMap::default()
        };
        bpf_call(
            BPF_MAP_UPDATE_ELEM,
            (&attr as *const BpfAttrMap).cast(),
            size_of::<BpfAttrMap>(),
        )
        .map(|_| ())
    }
    pub fn delete<K: Sized>(&self, key: &K) -> io::Result<()> {
        if size_of::<K>() != self.1.key_size as usize {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "BPF map key ABI mismatch",
            ));
        }
        let attr = BpfAttrMap {
            map_fd: self.0.as_raw_fd() as u32,
            key: (key as *const K) as u64,
            ..BpfAttrMap::default()
        };
        bpf_call(
            BPF_MAP_DELETE_ELEM,
            (&attr as *const BpfAttrMap).cast(),
            size_of::<BpfAttrMap>(),
        )
        .map(|_| ())
    }
}

/// The only supported writer for stage_weights. Rejects the old 24-byte map
/// before touching it. The kernel takes the same lock as the BPF reader.
pub struct WeightPublisher(BpfMapFile);
impl WeightPublisher {
    pub fn open(path: &str) -> io::Result<Self> {
        let map = BpfMapFile::from_pinned(path)?;
        if map.1.map_type != 2
            || map.1.key_size != 4
            || map.1.value_size != 32
            || map.1.max_entries != 1
        {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "stage_weights ABI mismatch: detach old loader and recreate v2 maps",
            ));
        }
        Ok(Self(map))
    }
    pub fn publish(&self, vector: WeightVector) -> io::Result<()> {
        self.0
            .update_flags(&0u32, &WeightState::new(vector, true), BPF_F_LOCK)
    }
    /// Explicitly mark the permanent array slot as unpublished.
    pub fn withdraw(&self, epoch: u32) -> io::Result<()> {
        let value = WeightVector {
            epoch,
            stage: [EQUAL_WEIGHT; STAGES],
            updated_mono_ns: 0,
        };
        self.0
            .update_flags(&0u32, &WeightState::new(value, false), BPF_F_LOCK)
    }
    pub fn read(&self) -> io::Result<WeightState> {
        let key = 0u32;
        let mut value = WeightState::default();
        let attr = BpfAttrMap {
            map_fd: self.0 .0.as_raw_fd() as u32,
            key: (&key as *const u32) as u64,
            value: (&mut value as *mut WeightState) as u64,
            flags: BPF_F_LOCK,
            ..BpfAttrMap::default()
        };
        bpf_call(
            BPF_MAP_LOOKUP_ELEM,
            (&attr as *const BpfAttrMap).cast(),
            size_of::<BpfAttrMap>(),
        )?;
        Ok(value)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn telemetry_coherent_updates_and_replacement() {
        let path =
            std::env::temp_dir().join(format!("bpos-abi-{}-{}", std::process::id(), mono_ns()));
        let map = std::sync::Arc::new(TelemetryMap::create(&path, 8).unwrap());
        assert!(TelemetryMap::create(&path, 8).is_err()); // never truncate a live mapping
        let reader = TelemetryMap::open(&path).unwrap();
        let writer = map.clone();
        let h = std::thread::spawn(move || {
            for n in 1..20_000 {
                writer.publish(&Snapshot {
                    run_id: n,
                    count: [n; 3],
                    compute_cpu_ns: [n * 7; 3],
                    worker_cpu_ns: [n * 11; 3],
                    observed_mono_ns: n * 13,
                    healthy: true,
                    ..Snapshot::default()
                });
            }
        });
        let mut accepted = 0;
        for _ in 0..20_000 {
            if let Ok(s) = reader.snapshot() {
                assert_eq!(s.count, [s.run_id; 3]);
                assert_eq!(s.compute_cpu_ns, [s.run_id * 7; 3]);
                assert_eq!(s.worker_cpu_ns, [s.run_id * 11; 3]);
                assert_eq!(s.observed_mono_ns, s.run_id * 13);
                accepted += 1;
            }
        }
        h.join().unwrap();
        assert!(accepted > 0);
        std::fs::remove_file(&path).unwrap();
        let replacement = TelemetryMap::create(&path, 4).unwrap();
        assert!(!reader.is_current(&path).unwrap());
        assert!(replacement.is_current(&path).unwrap());
        std::fs::remove_file(path).unwrap();
    }
    #[test]
    fn abi_sizes() {
        assert_eq!(size_of::<WeightVector>(), 24);
        assert_eq!(size_of::<StageEntry>(), 8);
        assert_eq!(size_of::<WeightState>(), 32);
        assert_eq!(std::mem::offset_of!(WeightState, value), 8);
        assert_eq!(std::mem::offset_of!(WeightVector, updated_mono_ns), 16);
        assert_eq!(size_of::<RunEvent>(), 160);
        assert_eq!(std::mem::offset_of!(RunEvent, publication), 48);
        assert_eq!(std::mem::offset_of!(RunEvent, tid), 72);
        assert_eq!(std::mem::offset_of!(RunEvent, exec_start_ns), 104);
    }
    #[test]
    fn run_event_decoding_checks_length_and_offsets() {
        assert!(RunEvent::from_bytes(&[0; 104]).is_err());
        assert!(RunEvent::from_bytes(&[0; 136]).is_err());
        assert!(RunEvent::from_bytes(&[0; 144]).is_err());
        let mut raw = [0u8; 160];
        raw[48..52].copy_from_slice(&123u32.to_ne_bytes());
        raw[84..88].copy_from_slice(&1500u32.to_ne_bytes());
        raw[128..136].copy_from_slice(&98765u64.to_ne_bytes());
        raw[136..144].copy_from_slice(&1u64.to_ne_bytes());
        raw[144..152].copy_from_slice(&99u64.to_ne_bytes());
        raw[152..160].copy_from_slice(&67u64.to_ne_bytes());
        let event = RunEvent::from_bytes(&raw).unwrap();
        assert_eq!(event.publication.epoch, 123);
        assert_eq!(event.effective_weight, 1500);
        assert_eq!(event.vtime_after, 98765);
        assert_eq!(event.renewed, 1);
        assert_eq!(event.resume_cpu_ns, 99);
        assert_eq!(event.resume_vtime_before, 67);
    }
    #[test]
    fn cpu_list_parsing() {
        assert_eq!(parse_cpus("1, 2").unwrap(), vec![1, 2]);
        assert!(parse_cpus("one").is_err());
    }
}

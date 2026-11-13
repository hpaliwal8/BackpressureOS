//! Linux-only shared-memory telemetry and minimal BPF/syscall bindings.
//! No Rust external dependencies. The shared-memory ABI uses atomics so
//! cross-process observations never race with non-atomic Rust reads/writes.
#![cfg(target_os = "linux")]
use std::ffi::{c_int, c_long, c_void, CString};
use std::fs::{File, OpenOptions};
use std::io;
use std::mem::size_of;
use std::os::fd::{AsRawFd, FromRawFd};
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;
use std::ptr::NonNull;
use std::sync::atomic::{AtomicU32, AtomicU64, Ordering};

pub const STAGES: usize = 3;
pub const TELEMETRY_PATH: &str = "/dev/shm/backpressureos_telemetry";
pub const WEIGHTS_PATH: &str = "/sys/fs/bpf/bpos_stage_weights";
pub const TASKS_PATH: &str = "/sys/fs/bpf/bpos_stage_tids";
pub const TELEMETRY_MAGIC: u32 = 0x42504f53;
pub const ABI_VERSION: u32 = 1;
pub const WEIGHT_SCALE: u32 = 3000;
pub const EQUAL_WEIGHT: u32 = 1000;
pub const SCHED_EXT: i32 = 7;

#[repr(C)]
#[derive(Debug, Clone, Copy, Default)]
pub struct WeightVector {
    pub epoch: u32,
    pub stage: [u32; STAGES],
    pub updated_mono_ns: u64,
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
}

/// All fields that can be concurrently accessed are atomic; `seq` additionally
/// makes the full snapshot logically consistent. A single writer serializes
/// writes using an application-level mutex.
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
}

#[repr(C)]
struct Timespec { sec: c_long, nsec: c_long }
#[repr(C)]
struct SchedParam { priority: c_int }

unsafe extern "C" {
    fn mmap(addr: *mut c_void, length: usize, prot: c_int, flags: c_int, fd: c_int, offset: i64) -> *mut c_void;
    fn munmap(addr: *mut c_void, length: usize) -> c_int;
    fn clock_gettime(id: c_int, ts: *mut Timespec) -> c_int;
    fn syscall(number: c_long, ...) -> c_long;
    fn sched_setscheduler(pid: c_int, policy: c_int, param: *const SchedParam) -> c_int;
    fn sched_setaffinity(pid: c_int, cpusetsize: usize, mask: *const u8) -> c_int;
}

pub fn clock_ns(clock: i32) -> io::Result<u64> {
    let mut ts = Timespec { sec: 0, nsec: 0 };
    if unsafe { clock_gettime(clock, &mut ts) } != 0 { return Err(io::Error::last_os_error()); }
    Ok(ts.sec as u64 * 1_000_000_000 + ts.nsec as u64)
}
pub fn mono_ns() -> u64 { clock_ns(1).expect("CLOCK_MONOTONIC unavailable") }
pub fn thread_cpu_ns() -> u64 { clock_ns(3).expect("CLOCK_THREAD_CPUTIME_ID unavailable") }
pub fn process_cpu_ns() -> u64 { clock_ns(2).expect("CLOCK_PROCESS_CPUTIME_ID unavailable") }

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
    pub fn create<P: AsRef<Path>>(path: P, capacity: u32) -> io::Result<Self> {
        let file = OpenOptions::new().create(true).truncate(true).read(true).write(true)
            .mode(0o600).open(path)?;
        file.set_len(size_of::<SharedTelemetry>() as u64)?;
        let result = Self::map(file)?;
        // SAFETY: newly created file mapping has exclusively owned storage.
        unsafe { result.ptr.as_ptr().write(std::mem::zeroed::<SharedTelemetry>()); }
        let s = result.state();
        s.capacity.store(capacity, Ordering::Relaxed);
        s.version.store(ABI_VERSION, Ordering::Relaxed);
        s.magic.store(TELEMETRY_MAGIC, Ordering::Release);
        Ok(result)
    }
    pub fn open<P: AsRef<Path>>(path: P) -> io::Result<Self> {
        let file = OpenOptions::new().read(true).write(true).open(path)?;
        if file.metadata()?.len() != size_of::<SharedTelemetry>() as u64 {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "telemetry size mismatch"));
        }
        let result = Self::map(file)?;
        let s = result.state();
        if s.magic.load(Ordering::Acquire) != TELEMETRY_MAGIC || s.version.load(Ordering::Acquire) != ABI_VERSION {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "telemetry ABI mismatch or not initialized"));
        }
        Ok(result)
    }
    fn map(file: File) -> io::Result<Self> {
        let addr = unsafe { mmap(std::ptr::null_mut(), size_of::<SharedTelemetry>(), 3, 1, file.as_raw_fd(), 0) };
        if addr as isize == -1 { return Err(io::Error::last_os_error()); }
        let ptr = NonNull::new(addr.cast::<SharedTelemetry>()).expect("mmap returned null");
        Ok(Self { _file: file, ptr })
    }
    fn state(&self) -> &SharedTelemetry { unsafe { self.ptr.as_ref() } }

    /// Call under the benchmark's telemetry mutex: exactly one writer.
    pub fn publish(&self, snap: &Snapshot) {
        let s = self.state();
        s.seq.fetch_add(1, Ordering::AcqRel); // odd = write in progress
        s.capacity.store(snap.capacity, Ordering::Relaxed);
        for i in 0..STAGES {
            s.queued[i].store(snap.queued[i], Ordering::Relaxed);
            s.held[i].store(snap.held[i], Ordering::Relaxed);
            s.count[i].store(snap.count[i], Ordering::Relaxed);
            s.compute_cpu_ns[i].store(snap.compute_cpu_ns[i], Ordering::Relaxed);
            s.last_sample_ns[i].store(snap.last_sample_ns[i], Ordering::Relaxed);
        }
        s.offered.store(snap.offered, Ordering::Relaxed);
        s.completed.store(snap.completed, Ordering::Relaxed);
        s.done.store(snap.done as u32, Ordering::Relaxed);
        s.seq.fetch_add(1, Ordering::Release); // even = complete
    }
    pub fn snapshot(&self) -> io::Result<Snapshot> {
        let s = self.state();
        for _ in 0..500 {
            let first = s.seq.load(Ordering::Acquire);
            if first & 1 != 0 { std::hint::spin_loop(); continue; }
            let mut snap = Snapshot { capacity: s.capacity.load(Ordering::Relaxed), ..Snapshot::default() };
            for i in 0..STAGES {
                snap.queued[i] = s.queued[i].load(Ordering::Relaxed);
                snap.held[i] = s.held[i].load(Ordering::Relaxed);
                snap.count[i] = s.count[i].load(Ordering::Relaxed);
                snap.compute_cpu_ns[i] = s.compute_cpu_ns[i].load(Ordering::Relaxed);
                snap.last_sample_ns[i] = s.last_sample_ns[i].load(Ordering::Relaxed);
            }
            snap.offered = s.offered.load(Ordering::Relaxed);
            snap.completed = s.completed.load(Ordering::Relaxed);
            snap.done = s.done.load(Ordering::Relaxed) != 0;
            if first == s.seq.load(Ordering::Acquire) { return Ok(snap); }
        }
        Err(io::Error::new(io::ErrorKind::WouldBlock, "unstable telemetry snapshot"))
    }
}
impl Drop for TelemetryMap {
    fn drop(&mut self) { unsafe { munmap(self.ptr.as_ptr().cast(), size_of::<SharedTelemetry>()); } }
}

/// Current thread's kernel TID without architecture-specific syscall constants.
pub fn gettid() -> io::Result<u32> {
    let link = std::fs::read_link("/proc/thread-self")?;
    let tid = link.file_name().and_then(|n| n.to_str())
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "unexpected /proc/thread-self"))?;
    tid.parse::<u32>().map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))
}
pub fn pin_current_thread(cpus: &[usize]) -> io::Result<()> {
    let mut bits = [0u8; 128]; // supports CPU indices 0..1023
    if cpus.is_empty() || cpus.iter().any(|&cpu| cpu >= bits.len() * 8) {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "invalid CPU affinity list"));
    }
    for &cpu in cpus { bits[cpu / 8] |= 1 << (cpu % 8); }
    if unsafe { sched_setaffinity(0, bits.len(), bits.as_ptr()) } != 0 { return Err(io::Error::last_os_error()); }
    Ok(())
}
pub fn parse_cpus(s: &str) -> io::Result<Vec<usize>> {
    let values = s.split(',').map(|x| x.trim().parse::<usize>())
        .collect::<Result<Vec<_>,_>>().map_err(|e| io::Error::new(io::ErrorKind::InvalidInput, e))?;
    if values.is_empty() { return Err(io::Error::new(io::ErrorKind::InvalidInput, "empty CPU list")); }
    Ok(values)
}
pub fn set_sched_ext(enable: bool) -> io::Result<()> {
    let param = SchedParam { priority: 0 };
    let policy = if enable { SCHED_EXT } else { 0 };
    if unsafe { sched_setscheduler(0, policy, &param) } != 0 { return Err(io::Error::last_os_error()); }
    Ok(())
}

#[cfg(target_arch = "x86_64")]
const SYS_BPF: c_long = 321;
#[cfg(target_arch = "aarch64")]
const SYS_BPF: c_long = 280;
#[cfg(not(any(target_arch = "x86_64", target_arch = "aarch64")))]
compile_error!("BPF syscall ABI currently supports only x86_64 and aarch64");
const BPF_MAP_UPDATE_ELEM: c_long = 2;
const BPF_MAP_DELETE_ELEM: c_long = 3;
const BPF_OBJ_GET: c_long = 7;

#[repr(C)]
#[derive(Default)]
struct BpfAttrMap { map_fd: u32, pad: u32, key: u64, value: u64, flags: u64 }
#[repr(C)]
#[derive(Default)]
struct BpfAttrObject { pathname: u64, bpf_fd: u32, file_flags: u32, path_fd: i32, pad: u32 }
fn bpf_call(cmd: c_long, arg: *const c_void, size: usize) -> io::Result<c_int> {
    let ret = unsafe { syscall(SYS_BPF, cmd, arg, size) };
    if ret < 0 { Err(io::Error::last_os_error()) } else { Ok(ret as c_int) }
}

pub struct BpfMapFile(File);
impl BpfMapFile {
    pub fn from_pinned(path: &str) -> io::Result<Self> {
        let c = CString::new(path).map_err(|e| io::Error::new(io::ErrorKind::InvalidInput, e))?;
        let arg = BpfAttrObject { pathname: c.as_ptr() as u64, ..BpfAttrObject::default() };
        let fd = bpf_call(BPF_OBJ_GET, (&arg as *const BpfAttrObject).cast(), size_of::<BpfAttrObject>())?;
        // SAFETY: SYS_bpf returns a new owned file descriptor on success.
        Ok(Self(unsafe { File::from_raw_fd(fd) }))
    }
    pub fn update<K: Sized, V: Sized>(&self, key: &K, value: &V) -> io::Result<()> {
        let attr = BpfAttrMap { map_fd: self.0.as_raw_fd() as u32, key: (key as *const K) as u64,
            value: (value as *const V) as u64, ..BpfAttrMap::default() };
        bpf_call(BPF_MAP_UPDATE_ELEM, (&attr as *const BpfAttrMap).cast(), size_of::<BpfAttrMap>()).map(|_| ())
    }
    pub fn delete<K: Sized>(&self, key: &K) -> io::Result<()> {
        let attr = BpfAttrMap { map_fd: self.0.as_raw_fd() as u32, key: (key as *const K) as u64,
            ..BpfAttrMap::default() };
        bpf_call(BPF_MAP_DELETE_ELEM, (&attr as *const BpfAttrMap).cast(), size_of::<BpfAttrMap>()).map(|_| ())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn abi_sizes() {
        assert_eq!(size_of::<WeightVector>(), 24);
        assert_eq!(size_of::<StageEntry>(), 8);
    }
    #[test] fn cpu_list_parsing() {
        assert_eq!(parse_cpus("1, 2").unwrap(), vec![1,2]);
        assert!(parse_cpus("one").is_err());
    }
}

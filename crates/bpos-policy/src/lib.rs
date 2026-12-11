//! BackpressureOS control policy: H1 cost adaptation; H2 queue feedback.
//! No kernel dependency. Test this crate before debugging sched_ext.
use bpos_ipc::{Snapshot, STAGES, WEIGHT_SCALE};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Equal,
    Static,
    Cost,
    Frozen,
    Full,
}
impl Mode {
    pub fn parse(s: &str) -> Result<Self, String> {
        match s {
            "equal" => Ok(Self::Equal),
            "static" => Ok(Self::Static),
            "cost" => Ok(Self::Cost),
            "frozen" => Ok(Self::Frozen),
            "full" => Ok(Self::Full),
            _ => Err(format!("invalid policy mode '{s}'")),
        }
    }
}

/// Validate a true fixed-weight baseline against the kernel's vector contract.
/// Call this when accepting configuration, before starting any workers.
pub fn validate_static_weights(weights: [u32; STAGES]) -> Result<(), String> {
    if weights.iter().any(|w| !(150..=2700).contains(w)) {
        return Err("static weights must each be in 150..=2700".into());
    }
    if weights.iter().map(|&w| u64::from(w)).sum::<u64>() != u64::from(WEIGHT_SCALE) {
        return Err(format!("static weights must sum to {WEIGHT_SCALE}"));
    }
    Ok(())
}

#[derive(Debug, Clone)]
pub struct Policy {
    pub mode: Mode,
    pub static_weights: [u32; STAGES],
    pub frozen: [f64; STAGES],
    pub cost_tau_ms: f64,
    pub weight_tau_ms: f64,
    cost_ns: [Option<f64>; STAGES],
    last_count: [u64; STAGES],
    last_cpu_ns: [u64; STAGES],
    last_cost_update_ns: [u64; STAGES],
    weights: [f64; STAGES],
    last_tick_ns: Option<u64>,
}

impl Policy {
    pub fn new(mode: Mode) -> Self {
        Self {
            mode,
            static_weights: [1000; STAGES],
            frozen: [1.0, 1.0, 1.5],
            cost_tau_ms: 100.0,
            weight_tau_ms: 100.0,
            cost_ns: [None; STAGES],
            last_count: [0; STAGES],
            last_cpu_ns: [0; STAGES],
            last_cost_update_ns: [0; STAGES],
            weights: [1.0 / 3.0; STAGES],
            last_tick_ns: None,
        }
    }
    pub fn costs(&self) -> [Option<f64>; STAGES] {
        self.cost_ns
    }
    pub fn normalized_weights(&self) -> [f64; STAGES] {
        self.weights
    }
    /// Start the next smoothing interval at an equal-weight decision. Cost
    /// estimates and their independent update clocks survive a transient fault.
    pub fn record_equal_output(&mut self, now_ns: u64) {
        self.weights = [1.0 / STAGES as f64; STAGES];
        self.last_tick_ns = Some(now_ns);
    }
    pub fn tick(&mut self, s: &Snapshot, now_ns: u64) -> [u32; STAGES] {
        // A standalone first observation can initialize costs. Smoothing needs
        // two clock readings (or an explicitly recorded equal baseline).
        let dt_ms = self
            .last_tick_ns
            .replace(now_ns)
            .map_or(0.0, |last| now_ns.saturating_sub(last) as f64 / 1e6);
        if self.mode == Mode::Static {
            // Static output has no cold-start requirement, smoothing, cost
            // adaptation, or queue correction. Configuration must be validated
            // by the caller; retain equal fallback if a caller bypasses that.
            let fixed = if validate_static_weights(self.static_weights).is_ok() {
                self.static_weights
            } else {
                [1000; STAGES]
            };
            self.weights = fixed.map(|w| f64::from(w) / f64::from(WEIGHT_SCALE));
            return fixed;
        }

        for i in 0..STAGES {
            if s.count[i] > self.last_count[i] && s.compute_cpu_ns[i] >= self.last_cpu_ns[i] {
                let n = s.count[i] - self.last_count[i];
                let avg = (s.compute_cpu_ns[i] - self.last_cpu_ns[i]) as f64 / n as f64;
                if avg.is_finite() && (100.0..=60_000_000_000.0).contains(&avg) {
                    self.cost_ns[i] = Some(match self.cost_ns[i] {
                        None => avg,
                        Some(old) => {
                            let elapsed =
                                now_ns.saturating_sub(self.last_cost_update_ns[i]) as f64 / 1e6;
                            let alpha = (-elapsed / self.cost_tau_ms.max(0.001)).exp();
                            alpha * old + (1.0 - alpha) * avg
                        }
                    });
                    self.last_cost_update_ns[i] = now_ns;
                }
            }
            self.last_count[i] = s.count[i];
            self.last_cpu_ns[i] = s.compute_cpu_ns[i];
        }

        let mut target = [1.0 / 3.0; STAGES];
        if self.mode != Mode::Equal && self.cost_ns.iter().all(Option::is_some) {
            let mut x = [0.0f64; 4];
            for i in 0..STAGES {
                x[i] = ((s.queued[i] as f64 + s.held[i] as f64) / (s.capacity.max(1) as f64 + 1.0))
                    .clamp(0.0, 1.0);
            }
            let mut score = [0.0f64; STAGES];
            for i in 0..STAGES {
                let mult = match self.mode {
                    Mode::Equal | Mode::Static | Mode::Cost => 1.0,
                    Mode::Frozen => self.frozen[i].clamp(0.5, 2.0),
                    Mode::Full => (1.0 + x[i] - x[i + 1]).clamp(0.5, 2.0),
                };
                score[i] = self.cost_ns[i].unwrap_or(1.0) * mult;
            }
            let sum: f64 = score.iter().sum();
            if sum.is_finite() && sum > 0.0 {
                for i in 0..STAGES {
                    target[i] = 0.05 + 0.85 * score[i] / sum;
                }
            }
        }
        let alpha = (-dt_ms / self.weight_tau_ms.max(0.001)).exp();
        for i in 0..STAGES {
            self.weights[i] = alpha * self.weights[i] + (1.0 - alpha) * target[i];
        }
        quantize(self.weights)
    }
}

/// Largest-remainder integer quantization preserves sum exactly; no task is
/// assigned a zero weight. Equal task weights are [1000, 1000, 1000].
pub fn quantize(weights: [f64; STAGES]) -> [u32; STAGES] {
    let sum: f64 = weights.iter().sum();
    if !sum.is_finite() || sum <= 0.0 {
        return [1000; STAGES];
    }
    let raw = weights.map(|x| x.max(0.0) / sum * WEIGHT_SCALE as f64);
    let mut out = raw.map(|x| x.floor() as u32);
    let mut missing = WEIGHT_SCALE - out.iter().sum::<u32>();
    while missing > 0 {
        let mut best = 0;
        for i in 1..STAGES {
            if (raw[i] - out[i] as f64) > (raw[best] - out[best] as f64) {
                best = i;
            }
        }
        out[best] += 1;
        missing -= 1;
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    fn samples() -> Snapshot {
        Snapshot {
            capacity: 16,
            count: [5; 3],
            compute_cpu_ns: [10_000_000, 15_000_000, 20_000_000],
            queued: [2, 14, 2],
            held: [1; 3],
            ..Snapshot::default()
        }
    }
    #[test]
    fn equal_is_equal_even_under_congestion() {
        let mut p = Policy::new(Mode::Equal);
        assert_eq!(p.tick(&samples(), 1_000_000), [1000; 3]);
    }
    #[test]
    fn static_weights_hold_from_cold_start_through_changing_telemetry() {
        let mut p = Policy::new(Mode::Static);
        p.static_weights = [1500, 750, 750];
        p.weight_tau_ms = 60_000.0;
        assert_eq!(p.tick(&Snapshot::default(), 1_000_000), [1500, 750, 750]);
        let mut s = samples();
        for tick in 1..=100 {
            s.count = [tick * 5, tick * 2, tick];
            s.compute_cpu_ns = [tick * 1_000_000, tick * 10_000_000, tick * 40_000_000];
            s.queued = if tick.is_multiple_of(2) {
                [16, 0, 0]
            } else {
                [0, 0, 16]
            };
            assert_eq!(p.tick(&s, tick * 20_000_000), [1500, 750, 750]);
        }
        assert_eq!(p.normalized_weights(), [0.5, 0.25, 0.25]);
    }
    #[test]
    fn static_configuration_validation() {
        assert_eq!(Mode::parse("static").unwrap(), Mode::Static);
        for valid in [
            [1000; 3],
            [2700, 150, 150],
            [150, 2700, 150],
            [150, 150, 2700],
        ] {
            assert!(validate_static_weights(valid).is_ok(), "{valid:?}");
        }
        for invalid in [
            [149, 1500, 1351],
            [2701, 150, 150],
            [1000, 1000, 999],
            [u32::MAX; 3],
        ] {
            assert!(validate_static_weights(invalid).is_err(), "{invalid:?}");
        }
    }
    #[test]
    fn static_defaults_and_invalid_configuration_fail_closed() {
        let mut p = Policy::new(Mode::Static);
        assert_eq!(p.tick(&samples(), 1_000_000), [1000; 3]);
        p.static_weights = [1000, 1000, 1001];
        assert_eq!(p.tick(&samples(), 20_000_000), [1000; 3]);
    }
    #[test]
    fn cold_start_requires_samples_from_every_stage() {
        let mut p = Policy::new(Mode::Cost);
        let mut s = samples();
        s.count[2] = 0;
        assert_eq!(p.tick(&s, 1_000_000), [1000; 3]);
    }
    #[test]
    fn cost_adaptation_emphasizes_expensive_stage() {
        let mut p = Policy::new(Mode::Cost);
        p.record_equal_output(0);
        p.weight_tau_ms = 0.001;
        let w = p.tick(&samples(), 1_000_000);
        assert_eq!(w.iter().sum::<u32>(), WEIGHT_SCALE);
        assert!(w[2] > w[1] && w[1] > w[0], "{w:?}");
    }
    #[test]
    fn live_queue_feedback_differs_from_cost_only() {
        let mut p = Policy::new(Mode::Full);
        p.record_equal_output(0);
        p.weight_tau_ms = 0.001;
        let w = p.tick(&samples(), 1_000_000);
        assert!(w[1] > w[0], "{w:?}");
        assert_eq!(w.iter().sum::<u32>(), WEIGHT_SCALE);
    }
    #[test]
    fn feedback_frozen_multiplier_is_distinct() {
        let mut p = Policy::new(Mode::Frozen);
        p.record_equal_output(0);
        p.weight_tau_ms = 0.001;
        let w = p.tick(&samples(), 1_000_000);
        assert!(w[2] > w[0]);
    }
    #[test]
    fn quantization_preserves_sum() {
        for w in [[0.1, 0.2, 0.7], [0.05, 0.05, 0.9], [1.0, 1.0, 1.0]] {
            let q = quantize(w);
            assert_eq!(q.iter().sum::<u32>(), WEIGHT_SCALE);
            assert!(q.iter().all(|x| *x > 0));
        }
    }
    #[test]
    fn zero_completions_do_not_clear_last_estimate() {
        let mut p = Policy::new(Mode::Cost);
        p.tick(&samples(), 1_000_000);
        let old = p.costs();
        p.tick(&samples(), 21_000_000);
        assert_eq!(old, p.costs());
    }

    #[test]
    fn recovery_smooths_from_the_last_equal_output_and_retains_costs() {
        let mut p = Policy::new(Mode::Cost);
        p.record_equal_output(0);
        let s = samples();
        let previous = p.tick(&s, 1_000_000_000);
        assert_ne!(previous, [1000; STAGES]);
        let costs = p.costs();
        p.record_equal_output(1_020_000_000);
        p.record_equal_output(2_000_000_000);
        let recovered = p.tick(&s, 2_020_000_000);
        // Target is proportional to costs 2:3:4 plus the 5% floor.
        // Starting from equal for 20 ms yields [949,1000,1051].
        assert_eq!(recovered, [949, 1000, 1051]);
        assert_eq!(p.costs(), costs);
    }
}

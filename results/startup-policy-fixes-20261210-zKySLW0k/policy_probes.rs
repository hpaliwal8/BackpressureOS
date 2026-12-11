
// Append this test module to a temporary copy of the production controller.
#[cfg(test)]
mod policy_review {
    use super::*;

    const MS: u64 = 1_000_000;

    fn setup(interval_ms: u64) -> (Config, Tracking, Snapshot) {
        let config = Config {
            telemetry: PathBuf::new(), output: PathBuf::new(), mode: Mode::Cost,
            interval_ms, frozen: [1.0; STAGES], static_weights: [1000; STAGES],
            backend: BackendKind::Dry, max_seconds: 10, control_cpu: None,
            observation_ttl_ms: 250,
        };
        let mut tracking = Tracking::new(&config);
        let snapshot = Snapshot {
            run_id: 1, source_pid: 1, source_start_ticks: 1, capacity: 8,
            healthy: true, observed_mono_ns: 1_000 * MS, ..Snapshot::default()
        };
        assert_eq!(tracking.output(&snapshot, snapshot.observed_mono_ns, &config).1, "generation_reset");
        (config, tracking, snapshot)
    }

    #[test]
    fn counted_completion_waits_for_a_cost_estimate() {
        let (c, mut tracking, mut s) = setup(20);
        s.observed_mono_ns += 20 * MS;
        s.count = [1; STAGES];
        s.compute_cpu_ns = [99, 500_000, 800_000];
        let (weights, health) = tracking.output(&s, s.observed_mono_ns, &c);
        println!("counted_completion weights={weights:?} health={health} costs={:?}", tracking.policy.costs());
        assert_eq!(health, "cold_start");
        assert_eq!(tracking.policy.costs()[0], None);
        assert_eq!(weights, [1000; STAGES]);
    }

    #[test]
    fn first_adaptive_step_uses_1ms_and_1000ms_intervals() {
        let mut outputs = Vec::new();
        for interval in [1, 1_000] {
            let (c, mut tracking, mut s) = setup(interval);
            s.observed_mono_ns += interval * MS;
            s.count = [1; STAGES];
            s.compute_cpu_ns = [600_000, 150_000, 100_000];
            let (weights, health) = tracking.output(&s, s.observed_mono_ns, &c);
            println!("first_qualified_step elapsed_ms={interval} weights={weights:?}");
            assert_eq!(health, "healthy");
            outputs.push(weights);
        }
        assert_eq!(outputs, [[1009, 996, 995], [1950, 600, 450]]);
    }

    #[test]
    fn cold_start_retains_distinct_cost_observations() {
        let (c, mut tracking, mut s) = setup(20);
        let mut stream = Policy::new(Mode::Cost);
        s.observed_mono_ns += 20 * MS;
        s.count = [1, 1, 0];
        s.compute_cpu_ns = [100_000, 400_000, 0];
        assert_eq!(tracking.output(&s, s.observed_mono_ns, &c).1, "cold_start");
        stream.tick(&s, s.observed_mono_ns);
        for i in 1..=10 {
            s.observed_mono_ns += 20 * MS;
            if i == 10 {
                s.count = [2, 2, 1];
                s.compute_cpu_ns = [1_000_000, 800_000, 400_000];
            }
            tracking.output(&s, s.observed_mono_ns, &c);
            stream.tick(&s, s.observed_mono_ns);
        }
        println!("cold_start stage_a_estimate_ns={:?} per_observation_ewma_ns={:?}",
                 tracking.policy.costs()[0], stream.costs()[0]);
        assert_eq!(tracking.policy.costs()[0], stream.costs()[0]);
        assert!(stream.costs()[0].unwrap() > 790_000.0);
    }
}

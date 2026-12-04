.PHONY: help build test fmt lint smoke check-kernel bpf loader clean
help:
	@printf 'Targets: build test fmt lint smoke check-kernel bpf loader clean\n'
build:
	cargo build --release --workspace
test:
	cargo test --workspace
	python3 -m unittest discover -s scripts -p 'test_*.py'
fmt:
	cargo fmt --all
	(cd crates/bpos-loader && cargo fmt)
lint:
	cargo clippy --workspace --all-targets -- -D warnings
smoke:
	bash scripts/smoke.sh
check-kernel:
	bash scripts/check-kernel.sh
bpf:
	bash scripts/build-bpf.sh
loader:
	cd crates/bpos-loader && cargo build --release
clean:
	cargo clean

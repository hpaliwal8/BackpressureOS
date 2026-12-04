# Local BackpressureOS delivery

- Report: `report/main.pdf`; source, previews, compiler logs and receipts are under `report/`.
- Agent visual review: complete; validated `report/visual-review.json` identifies this PDF and every page.
- Source: `source.tar.gz`, `source-identity.json`, `source-dirty.diff`, and the NUL-delimited Git status file.
- Raw evidence: `raw-evidence.tar.gz` preserves repository-relative `results/...` paths, including historical failures and interruptions.
- Completed evaluation: `results/m5-evaluation-003/plan.json` and `campaign-status.json`; all 630 recorded runs pass the packaging gates.
- Current mechanism evidence: `results/post-reboot-backend-001/publication/` and `results/post-reboot-backend-002/steps/` (including `cpu-share.png` and `reanalysis.json`). The first post-reboot allocation failure and its diagnosis remain under `results/post-reboot-backend-001/`.
- M3/M4 evidence: `results/m3/correctness-004/`, `results/m3/pilot-002/`, `results/m4-integration-002/`, and `results/m4-calibration-003/`; earlier backend evidence remains under `results/current-backend-001/`.
- Final fresh evaluation artifacts: `results/m5-evaluation-003/analysis/`, `report-figures/`, `latency-distributions/`, `diagnostics/`, and `pipeline-trace/`. Their tables, PDFs/PNGs, metadata, and input hashes are retained in the raw archive. Driver completion is `results/study-004/verification.json`; overhead analysis is `results/m5-overhead-001/analysis/`.
- Preserved interrupted studies and recovery: `results/m5-evaluation-001/`, `results/m5-evaluation-002/`, `results/m5-evaluation-001-analysis-amendment-001/`, `results/reboot-audit-001/`, and `results/study-002/supervisor-interruption.json`. Their observations are not reused in the fresh study.
- External access remains unverified: `results/m6-access-check-001/verification.json` records a read-only GitHub connector 404 and no sharing change.
- Live terminal rehearsal: `demo/recording.cast` and receipts; complete underlying run remains in the raw archive. This is not a Zoom recording.
- Integrity: `input-file-inventory.json` hashes inputs and labels archived/copied versus validation-only files; `SHA256SUMS` hashes package files except itself. `excluded-paths.json` names omissions.

This is a local package, not a submission. Zoom recording, audio/readability/duration, instructor access, user report technical/content review, and user review/submission remain external pending gates. No publishing or credentials setup was performed.

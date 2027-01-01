# Warning prerequisites

GoalTree reads evidence; it does not invoke a compiler. Enroll a goal in its operator-owned project manifest:
```toml
[artifacts.warning_receipt]
file = "evidence/warning-evidence.json"

[artifacts.manifest]
file = "Cargo.toml"
kind = "source"

[goals.example]
description = "Fix the client"
status = "CLOSED"
artifacts = ["client_source", "manifest"]
warning_evidence = "warning_receipt"
warning_runs = ["release-drm"]
```
The role must already expose the source artifacts and receipt. Existing legacy goals without an enrollment have no warning attestation. All named runs must succeed and cover **every** goal source artifact with the current SHA-256; changed, missing, invalid or inaccessible receipt/coverage is UNKNOWN, not CLEAN.

Receipt format (the hashes are illustrative):
```json
{"schema":"goaltree-warning-evidence/1","runs":[{"id":"release-drm","success":true,"sources":{"src/client.rs":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","Cargo.toml":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},"diagnostics":[{"path":"src/client.rs","code":"dead_code","message":"function is never used","symbol":"my_function","line":42}]}]}
```
Optional raw_sha256 and stderr_sha256 bind retained compiler logs. Each diagnostic must have a relative source path bound in sources. Optional symbol enables stable deduplication by path, lint and symbol; otherwise the diagnostic message identifies the warning. Duplicate lines/runs merge; unrelated file diagnostics do not gate this goal. Keep exact original source and raw logs; a new receipt supersedes, never erases, earlier build evidence.

Use `goaltree_mcp.warnings.normalize_cargo(run_id, source_hashes, jsonl_bytes, stderr_bytes)` for Cargo --message-format=json plus source-located manifest warnings. The producer must capture full unsuppressed output from the intended build, record hashes **before** it, verify unchanged afterward, and include every goal's source (including Cargo.toml with kind=source if scoped). This is an operator-provided evidence contract, not independent compiler attestation. A build-finished success event is required. Unlocated global Cargo summaries are not guessed as file warnings.

The roadmap adds stable OPEN warning prerequisites, independently actionable without first finishing their parent. A previously recorded CLOSED goal with an active warning or UNKNOWN evidence becomes effectively PARTIAL, as do CLOSED dependents; historical recorded status stays intact. The contract completion view is HELD after successful machine checkpoints until source-scoped evidence is clear. Existing branch/release/role checks remain; warning work on the destination goal itself can be prepared rather than deadlocking behind its own todos. Opening/reading the roadmap does not write files, run code, update manifests or authorize execution. A fresh clean receipt clears warning prerequisites without independently certifying other goal gates.

To require a common receipt/profile for all goals with declared source artifacts, use top-level `[warning_policy]` with the same `warning_evidence` and `warning_runs` fields. A goal may declare its own receipt and required runs where build profiles differ. Goals without source artifacts are not implicitly scanned.

Cargo normalization groups primary spans within each compiler diagnostic per file, deduplicates repeated raw records, and distinguishes identical messages at different locations. Generated symbols use the function and identifier found in the compiler's source excerpt when available, plus a diagnostic-message fingerprint. When context is absent or repeated at distinct locations, the exact span is used instead; fallback IDs can change when lines move. A producer with verified semantic identities can supply explicit symbols to keep those IDs stable.

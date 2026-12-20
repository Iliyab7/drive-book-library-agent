> Advanced Engine only. For a new installation start with [Agent Native](../START-HERE.md).

# CODEX_SCHEDULED_WORKER · 3.2.0

For a connector-only session follow the [native contract](NATIVE.md). The following instructions cover the persistent host only.

Start a session with the [installation prompt](../prompts/CODEX-INSTALL-FA.txt) and an authorized Drive folder. The controller runs isolated Codex CLI processes on one persistent host. No Dot workspace, ChatGPT Agent, GitHub wake, browser login automation or queue-size dispatch is involved. Keep the existing bound_cli and dot_native_hybrid entry points in run_library.py for previous installations.

## Provision

Use a trusted checkout pinned to the release commit, Python 3.11+ in a dedicated virtual environment, a private absolute STATE directory outside Git and LIBRARY set to the parent folder URL. For an extracted archive supply --trusted-pin with independently verified JSON containing commit, manifest (SHA-256 of MANIFEST.json) and version. Keep the installation read-only to untrusted users. A matching local digest establishes integrity relative to that pin. It cannot authenticate the original distribution by itself.

```sh
python tools/bootstrap_codex.py --library "$LIBRARY" --state "$STATE"
python tools/codex_scheduled.py doctor --state "$STATE"
python tools/codex_scheduled.py run --state "$STATE"
python tools/codex_scheduled.py report --state "$STATE"
python tools/codex_scheduled.py schedule --state "$STATE"
```

Google Application Default Credentials must authorize Drive and Sheets on this host. Enable both APIs and use a narrowly scoped account with edit rights on this worker. A chat connector alone cannot supply ADC. Provision serially. Installation reads the account, paginated children, existing headers and formulas, adds missing resources, activates versioned instructions and reopens the binding. Keep binding.json, queue.sqlite and operations together. Never share them between workers. A second installation with a different state directory cannot take over an active method. Use --worker CODEX-02 with a separate state directory for each additional worker.

Pass --wheels and --lock together to bootstrap for offline pip with a complete trusted hash-pinned requirements file and platform wheels. Dependencies are cached by interpreter, installed distributions, manifest and lock. No wheelhouse or credentials ship here. The doctor caches successful Persian print checks by tool and package fingerprint. Use Node 22, Playwright (CI uses 1.56.1) and Chromium. Set PLAYWRIGHT_MODULE to the absolute package directory or resolved entry if necessary. CHROMIUM_EXECUTABLE_PATH or PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH overrides Playwright's executablePath and PATH discovery. Keep browser and network protections intact. Missing Persian OCR does not disqualify selectable English text. Provision required OCR languages only for affected pages. Production needs a signed-in Codex CLI, model access per model_policy.py and a functioning isolated workspace. Validate capability with a synthetic run before activation.

## Operate

Pass a private options JSON via --options during install or upgrade. See [defaults](../templates/codex.json). One canonical book is finished before moving on. Bounded draft processors use adjacent PDF context, shared terminology, physical page slices and a single merge followed by separate Review and QA. Start with one processor and increase after measuring capacity. Use parallel_books and repeated --also STATE for independent worker queues on the same host. Each owns its own workbook and Inbox. Never configure a second writer on the same sheet.

The schedule command emits native automation arguments. On the bound host use automations.peek to find the exact worker title, create once or update the existing ID, then peek again and save the ID, cadence and enabled state privately. Use [the wake prompt](../prompts/CODEX-WAKE-FA.txt). Disable only that ID on stop_schedule. If the scheduler cannot reach the same host or rejects a 30-minute interval, use one authorized host timer running the run command every 30 minutes. Alternatively supervise watch with restart on failure for polling after each turn. The watch loop sleeps only after a turn. Native scheduling and watch are alternatives. A healthy lock holder keeps its work. A busy result never grants takeover. Compare last_content_at across observations. Never force release solely by age.

The controller reserves time before the host deadline. Limit pages_per_chunk to fit real quota. Timeout preserves the last verified checkpoint. POSIX children inherit an operation lock. An ambiguous worker without exit evidence waits for a sealed result or verified host reboot. Other host modes fail closed. AtomicCoordinator in scheduled_support.py defines the external integration contract for ephemeral_host and distributed_workers. Such a backend must atomically allocate increasing fencing tokens, enforce expiry on heartbeat and commit, and deduplicate event IDs at the write gateway. No distributed backend is bundled.

Checkpoint ZIPs in _system/Checkpoints include progress.json and checkpoint.json with source/run identity, content ranges, exceptions, glossary, structure and next action. Up to seven text deltas reference verified predecessors. Final production and corrections use full snapshots. Keep the entire chain. local_unverified and local_verified precede upload. persistent_verified requires byte readback. recoverable requires reopening the content. Missing or corrupt evidence causes recovery_failed and a hold. Restore authentic bytes under the recorded ID and verify ownership before resuming. Never infer text from a sheet cursor. The SQLite outbox remains pending through temporary failures. Events, runs and canonical state are projected together and read back. An ambiguous write is reconciled by identity before retry.

Pass --mapping once per worker on install, run, schedule or watch. Its private catalog-map.json is bound to the worker, root and sheet. Future wakes reopen it. JSON wrappers books and entries and aliases source_file_id and sha256 are accepted. Use UTF-8 CSV, a JSON array or XLSX (optional openpyxl) with input_file_id, input_sha256 and catalog_number as text. No ordinal fallback. With explicit allow_partial, independently accepted, documented gaps go to Partial Deliveries and the separate partial view. Full delivery counts exclude partial results.

Only a separately authorized registrar may run the following command against an existing central catalog with the current schema. Use one persistent registrar state for that target. The registrar reopens final files, independent reports and receipt, then skips matching revisions and rejects conflicts.

```sh
python tools/central_registrar.py --worker-state "$STATE" --central-sheet-id "$CENTRAL" --registrar-state "$REGISTRAR"
```

## Upgrade and measure

Stop the previous timer, drain and reconcile the existing dedicated 2.4.0 bound_cli worker, back up its workbook and state, verify the new release and install requirements-google.txt. Use its original STATE and the parent of its worker root.

```sh
python tools/codex_scheduled.py upgrade --state "$STATE" --library "$LIBRARY" --legacy-binding "$OLD_BINDING"
```

The migration preserves controller, identity, folders and historical rows. Retain the old binding and active method revision for rollback before new production. For shared or Dot deployments use a new dedicated worker and keep existing ownership. For subsequent upgrades omit --legacy-binding. Update checks are a separate administrative action. Never replace a live checkout while a book is open.

The local report counts unique versions. Production, Review and QA seconds are measured successful stage durations, including their I/O. Stopped seconds cover observed unavailability until retry. Tool error rate counts unavailable steps per attempted step. Unknown host downtime and unobserved API attempts cannot be inferred. Rolling 24-hour and seven-day rates count closed complete deliveries. A target of 100 in seven days needs 14.29 per day or 100.8 serial minutes per book including downtime. Validate on a representative authorized workload with measured pages, OCR mix, quality and costs before claiming sustained capacity.

## Operational options

Use --workspace-map with a private [ID map](../templates/workspace-map.example.json) or compatible binding and --dry-run on install. Repeat with --apply-adoption after reviewing the plan. Ownership, parents, edit rights and active methods are checked. The workbook is copied before mutation. The partial folder can also live under Output. Shared drives without demonstrable individual ownership are outside this adoption policy.

Set performance_profile to balanced, conservative or throughput. Measure consecutive synthetic runs at increasing processor counts, verify page boundaries and term consistency with independent roles and record the highest repeatable capacity in verified_processors. The default is one. Set continuous to true only where supported. Supply host_limit_seconds for bounded hosts. No watchdog interval is used as a processing deadline.

Build a new offline directory with `python tools/wheelhouse.py DIR --mode native` or --mode google under the matching Python 3.11+ interpreter, OS and architecture. Add --xlsx to include the optional Excel reader. Authenticate the generated requirements.lock separately. Use --native for dependency-only bootstrap without Google clients. Test the browser with `node tools/browser.mjs probe.pdf` and inspect Persian shaping, font embedding and A4 dimensions with pdffonts and pdfinfo. Run `tesseract --list-langs` and check pdftoppm. OCR is conditional on actual page content.

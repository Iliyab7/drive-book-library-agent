# Continuity acceptance and quality compatibility

## Baseline captured before implementation

From main and tag v3.0.0 at 5881e0ab651ef5620ed8d5364d60df3a7f6fed38, validate_kit passed, unittest ran 120 tests in 44.003s with no failures and the embedded Node suite passed 32 cases. The unit count already includes its wrapper. With a readable, writable processing job, true busy returned observe, false, null and omitted busy returned processing. An enabled 30-minute monitor-only schedule returned reuse against an automatic-production goal. These reproductions use synthetic inputs.

The baseline [standards](../standards/README.md) Git tree is 1ef0e22cd8213936510099bee0edfa9589ffc5f1. The SHA-256 of [output.json](../standards/output.json) is 3b2aa410509cc6d52d3b49468d4b524390cf376d6131c9cc8662192123217cae.

| 3.0 quality contract | Required in 3.1 | Check |
| --- | --- | --- |
| Complete, ordered physical coverage from cover to appendices, no missing or invented text | Reconcile source, chapters, lists, notes, references, page map, genuine blanks and gaps after joining | Source and segment tests, independent Review |
| Full natural Persian, consistent domain terminology, tone, names, quotes, conditions, numbers and units | One versioned glossary and style, no summary, validate transitions and mixed-language decisions | Review original PDF against both texts |
| Figures, diagrams, tables, formulas, symbols, exercises, worksheets and footnotes | Preserve data, captions, space and cross-page continuity, document unrecoverable damage | Pipeline asset tests and visual inspection |
| Unmodified PDF and original Markdown, plus translated Markdown and offline HTML when applicable | Same inventory, title, author, version, relative links and embedded assets | Hash checks and delivery proof |
| RTL, typography, navigation, responsive desktop/mobile, A4 | Real rendering and visual inspection of every print page | Independent QA or pending |
| Two roles independent of producer and each other | Recheck merged bytes and revision after corrections | Reject stale or incomplete evidence |
| Destination, catalog, receipt and source identity | Reopen before closure, one registration, retain evidence | Interrupted-write tests |
| Partial delivery | Explicit permission, useful output and identical evidenced content gaps in both reports, separate count | Missing QA never qualifies |

## Reproduction and limits

Run these from the root with the development dependencies in the validation workflow. The Python harness invokes both JS suites with an empty PATH. Their case counts are nested under two unittest wrappers.

```sh
python -B tools/validate_kit.py
python -B -m unittest discover -s tests -v
node --test tests/agent_native.test.mjs tests/continuity.test.mjs
git diff --exit-code 5881e0ab651ef5620ed8d5364d60df3a7f6fed38 -- standards/
```

[New controls](../tests/continuity.test.mjs) · [Integration checks](../tests/test_continuity.py) · [Existing host suite](CODEX.md) · [Previous pilot](AGENT-NATIVE.md)

| Acceptance cases | Evidence and test type |
| --- | --- |
| 1–6 | Unit selection requests only stage capabilities. A child process uses the real Poppler reader with no Python, Node, browser, CLI or OCR on PATH. The separate tool-assisted local exercise below includes actual translation. |
| 7–14 | Continuous callbacks, persisted bytes reopened through a clean reader, missing/corrupt content and changed source tests. Real restart in the pilot. |
| 15–22 | Synthetic owner states, fresh private runs, immutable writes, changed fences, refused shared effects, overlapping pages and conflicting translations. |
| 23–28 | Typed receipt keys, exact schedule readback, duplicate/missing identity, separate wake evidence and stalled run diagnostics with synthetic events. |
| 29–32 | Stage-specific failures, pending QA and registration with no new work, capacity and idle-to-active transitions. |
| 33–38 | Simulated 429 and lost responses, readback before retries, foreign and central targets. Existing test_native localized formula and test_scheduled batch projection checks exercise the advanced adapters without credentials. |
| 39–40 | Staged migration with restored content and retained binding. 100 synthetic state machines complete 500 ordered stage callbacks followed by a new arrival. No real book rate is inferred. |
| 41–48 | Prior test_pipeline covers dropped, reordered and duplicate blocks, mixed content, images, footnotes and table joins. New tests reject foreign glossary versions, stale reports, wrong bytes and missing evidence for any contract check. A real independent reviewer detects a planted numerical defect below. |
| 49–50 | Actual Chromium rendering and A4 printing plus offline visual review. Advanced cycle, scheduler, prior snapshot, 2.4 binding, isolation, migration, recovery and delivery suites remain enabled. |

## Real local end-to-end exercise

[Evidence](../evidence/continuity-pilot.json) contains synthetic reports and hashes. No user PDFs or account data were used. A local agent selected the first of two PDFs, extracted a new four-chapter English fixture with Poppler and reconstructed and translated the material into Persian. After storing two physical sections, the first process exited deliberately. A fresh process read the persisted content and glossary and resumed at page three. The reconstruction joined a split sentence and table and preserved an embedded chart, equation, exercise, answer line and footnote.

For a negative control the first rendering deliberately changed the volume in row B from 12.0 to 12.5 litres. An independent agent rejected it. Both translated files were corrected. The reviewer reopened the complete second revision and a separate QA agent checked the same hashes, 18 references, navigation, offline desktop and mobile layouts and both rendered A4 pages. Direct browser file navigation was restricted. A local origin served the same bytes with external requests blocked. A local coordinator moved the original with its folder, checked file identity and hashes, registered one receipt and immediately began extracting the second PDF. Reopening did not repeat the first delivery. The second book was started only. The replay used byte-identical files and the existing reports. These human-language and visual decisions are not inferred by CI.

## Field acceptance — NOT VERIFIED

Use separately authorized synthetic sandboxes, never production libraries for these checks.

1. With only native PDF and file tools, grant one agent access to a dedicated empty root. Adopt it twice and verify stable folder and catalog IDs. Add a selectable PDF and an image-only PDF. Confirm real source text and translation readback before any optional setup. Check that unavailable print or independent roles leave only the affected stage pending.
2. On real scoped Drive and Sheets, copy a test sheet with formula views, custom columns and leading-zero numbers. Confirm limited-range updates and no edits to historical rows, formula cells or another worker. Interrupt immediately after a move and after a receipt write. Reopen from a fresh session with no local files. Verify a single original ID, one receipt and one catalog entry. Trigger a transient failure via a test adapter, never by exhausting live quota.
3. Enable one authorized 30-minute schedule and reopen its exact instruction, ID, zone and next run. Repeat setup. Require one schedule. Observe an idle wake and a real new PDF arrival. Verify that an active writer is left untouched, uncertain ownership permits only consented private work, and a proven stop leads to owner reacquisition and a new durable section from the correct page. Record configuration, observed production and recovery separately. A monitor-only schedule fails an automatic-production trial.
4. For three no-progress wakes, check one diagnosis and no repeated unchanged message. Confirm that another eligible book proceeds. Test four isolated generic worker roots, then inspect each destination and parent for cross-writes.
5. For a seven-day trial, record a fixed cohort of 100 distinct authorized synthetic versions, observation start, page mix and host capacity. Reconcile evidence at 24 and 168 hours. Count only complete verified deliveries. Record partial deliveries, open gaps, elapsed time, verified pages, observed costs and human interventions separately. Compare the same quality gates across methods. Report unknown consumption as null.

For a separate interoperability check, revision 3 used stable segment IDs and an explicit chart caption. New independent Review and QA covered all six mapped segments, 18 PDF links, seven internal links and both printed pages. Both the native check and the unmodified advanced verify_files validated the exact same four files. The check stopped at delivery eligibility. It did not issue another receipt.

The 3.1 helper changes intentionally require the verified scope on scoped work, a real current owner before taking a new registration, full schedule evidence and explicit impact and ID on new partial gaps. Existing 3.0 test scenarios use those inputs. Legacy stored records are tested separately. The no-runtime child extraction is a real tool check only. JavaScript capability tests model agent choices and the JSON evidence tests check consistency of an already performed pilot. None of those tests launches a model or a live Google connector in CI.

## PR 5 regression checks

The original selector fixtures now include explicit scope. Positive schedule fixtures contain a future occurrence and observed mode. Production fixtures include before and after digests. Negative cases exercise the old incomplete inputs. Run the two Node suites above and the [disk trial](../tests/test_private_resume.py) with the normal unittest command.

The disk trial creates a real 318-page measurement PDF, checks every numbered sample with pypdf and Poppler, then starts four fresh [Node processes](../tests/private_resume.mjs). The first seeds 1–64. The next two reopen and validate content, select pages 65 and 193 with UNKNOWN ownership and write through 192 and 318 in separate create-only runs. The test compares draft fingerprints and the original source and catalog after each run. A fourth process checks refusal without ownership, consolidates only with a verified owner, reopens all pages, checks pending Review and QA before accepting their simulated evidence, and verifies four local files and a single catalog receipt on replay.

These are real local file and process checks. Schedule, permissions, ownership, Sheets and role attestations are simulated. The text uses a deterministic bilingual measurement template. This is not a quality evaluation of a 318-page literary translation or proof of live automatic recovery.

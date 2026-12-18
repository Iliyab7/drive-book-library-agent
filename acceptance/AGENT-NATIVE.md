# Agent Native acceptance

Run the developer suite with Node 22+ and the advanced test dependencies from CI.

```sh
python -B tools/validate_kit.py
python -B -m unittest discover -s tests -v
node --test tests/agent_native.test.mjs
```

The Python suite invokes the JS suite once with an empty PATH and no credential environment. The last command prints individual cases separately. Do not double-count the wrapper. No test requires a live user library.

| Scenarios | Evidence and scope |
| --- | --- |
| 1–5, 10–12, 21, 25 | [JS checks](../tests/agent_native.test.mjs) exercise capability selection, adoption, missing-only plans and rejected foreign scopes with synthetic resources. Node is the test harness. |
| 6–7, 18–20 | In-memory Drive and Sheets doubles, retry after move and registration, inventory, two independent decisions, changed bytes, partial policy and receipt conflict. No live service calls. |
| 8–9, 29 | Real temporary file save and reopen from a separate persisted record, corruption and read-set tests. Local workspace loss is simulated. |
| 13–17, 22–24, 30 | Simulated queue transitions through 100 books, controlled section merge, QA capability gates, idle wake, schedule reconciliation, healthy owner and blocked work. No scheduler installed. |
| 26–28 | [Cross-mode tests](../tests/test_agent_native.py) compare exact role lists for three policies, verify the pilot reports and read a synthetic seven-component 2.5 snapshot. Previous [advanced acceptance](CODEX.md) remains in force. Equal contracts cannot prove equal literary quality. |

## Local agent exercise

An agent processed [three synthetic English pages](../tests/fixtures/v2/nonfa.pdf) using local files, Poppler, agent-authored reconstruction and Persian translation, Pandoc, a browser and two separate agents. No Python production controller, CLI dispatch, ADC or persistent service was needed. Nine segments included a cross-page sentence and table. [Review](../evidence/native-pilot/review.json) and [QA](../evidence/native-pilot/qa.json) checked the same four hashes. QA inspected desktop, mobile, 27 source references and both A4 pages. [Browser observations](../evidence/native-pilot/browser.json) supplement the visual inspection. Local folder transfer, readback and catalog reuse were exercised. Only the reports are shipped.

This was a tool-assisted local run. A no-tools host, live Drive or Sheets, actual scheduled recovery, other agent products and 100 real deliveries in seven days still require authorized field trials.

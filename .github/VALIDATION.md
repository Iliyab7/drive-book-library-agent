# 4.0.1 validation

The public kit uses the installed PyMuPDF4LLM extraction library and Playwright/PyMuPDF QA libraries. It does not vendor these libraries or claim to implement a translation model.

Run from repository root with these optional tools installed.

    python .github/package.py ../dist
    python .github/test_kit.py

Sixteen synthetic regression tests cover responsive Persian content and embedded images, source identity, safe links, known template tokens, font loading, evidence preservation, input revision changes, print overflow and hidden content, upstream extraction, and failure cases. Tests leave independent content and visual approval pending.

An independent content reviewer and a separate QA agent also inspected a synthetic single-page source and Persian deliverables. The initial revision intentionally contained a transposed number. Neither technical checks nor the producer's report authorized delivery. Independent review rejected it. The producer corrected the number, unsupported author text and source references, and requested fresh review and QA against the changed hashes.

No live Google Drive book or private user data was used in package tests. This is a controlled synthetic handoff trial, not proof of sustained unattended Gemini production, arbitrary PDF fidelity, or the daily throughput target.

Docling-slim 2.159.2 native conversion failed for missing packaging and torch in the minimal install. It remains optional and unverified as a deployment default. PyMuPDF4LLM successfully extracted both synthetic text and an embedded figure. Workspace CLI skill/API documentation was checked, but authenticated Google API operations were not tested as part of this release. Existing connected API tools remain preferred where available.

The corrected synthetic revision passed independent content re-review and separate visual QA of all four viewport screenshots and its complete one-page A4 print. Both roles bound approval to the same source and output hashes. The short role filenames are synthetic fixture names; production still requires the standard title/author/version prefixes.

Corrected synthetic HTML SHA-256
d658260f7b40bf62e90efc9a49f2f98a8157a28d684a16cce8512e48ca088111

Corrected synthetic source SHA-256
a4d92eb4e9bef810eae7def239b847f49303db990f89687fa258d6e2fff0064d

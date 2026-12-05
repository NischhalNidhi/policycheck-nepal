# PolicyCheck Nepal: project log

Updated weekly. The board (GitHub Issues and milestones) is the source of truth for tasks; this log records what happened and why.

## Week of 30 Nov - 6 Dec 2026

**Done**
- Build plan written from the proposal, Blueprint and Build Guide (three zones, rules R1, R2, R3, R5 for the MVP, tests T01-T24).
- MVP built end to end: guard proxy, web app, scanner, policy reader with quote check, rules, signed evidence, visitor report.
- 12 planted test sites with answer sheets (5 realistic multi-page sites). All 44 unit and 14 end-to-end tests pass.
- Two independent reviews (Gemini via agy); 20 findings fixed, each with a test or a check on the server.
- Online copy in an isolated, rate-limited server container; code on GitHub; board set up with milestones M1-M5, Sprint 1 and MoSCoW labels.

**Decisions**
- SQLite and a worker thread instead of PostgreSQL and Redis; one scanner process per scan instead of Docker locally (laptop has no Docker and little memory). To be justified in the report.
- Keyword reader before AI claim extraction, so the pipeline works with no API key and is fully explainable; AI extraction will be measured against it.
- Online copy runs in live mode for testing; asked the supervisor whether it should return to demo mode until ethics approval.

**Reflection**
- The small planted sites were too tidy: the realistic sites exposed three reader weak spots (IP/email addresses read as postal addresses, Nepali time-first retention sentences, PDF policies).
- Several "small extras" (images, hosting) were done because online testing was requested; none displaced a Must item, but further extras wait until the Musts are done.

**Next (Sprint 1, 5-18 Dec)**: R4 (#9), cleanup job (#10), per-site scan limit (#11), ethics application (#12), permanent address (#13).

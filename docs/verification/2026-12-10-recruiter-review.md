# Recruiter-facing review — 10 December 2026

## Scope and source

Reviewed `jadAkeel/HR_recruiter_assistant`, its local source, public demo and current Render resources. Work is on `codex/recruiter-quality`, based on the currently deployed `7d29d5b`.

The GitHub default branch is `main` at `7e0176e`. The deployed code is already published on `codex/upwork-demo-readiness`, 27 commits ahead of that default branch. This is a branch synchronization problem, not missing code on GitHub. No default-branch merge or live deployment was performed in this review.

## Recruiter assessment

| Area | Finding | Current disposition |
| --- | --- | --- |
| First impression | Missing repository description/demo link; long README and generic Vite guide | GitHub metadata updated; English project documentation rewritten locally |
| Technical explanation | Old docs overstated role management, refresh-token rotation, license and live AI readiness | Claims aligned with actual source and observed deployment |
| Code structure | Existing routes/services/models split is useful; scoring lived inside a large matching module; unused candidate pages and template assets remained | Pure scoring extracted with compatible imports; six unused files removed; shared API URL handling |
| Correctness | Optional skills treated as required; concurrent embedding inserts could fail; failed embedding transactions could poison a successful CV task | Regressions fixed and covered by tests |
| User experience | Session reconnection could retry forever; lists hid failures as empty results; same-job reselection could leave matching disabled | Explicit retry states and error reporting; routing still enforces authentication |
| Availability | Render Free API, temporary PostgreSQL, rule-based LLM configuration | Free-only hosting accepted; database decision still pending |

The code has meaningful automated coverage and concrete domain rules. Removing decorative symbols alone would not establish maintainability. The remaining operational issues prevent calling this an always-available, fully verified AI demo.

## Changes

- Rewrote root, backend, frontend and deployment guides in English with verified capabilities, local commands and limits.
- Added a dependency/verification workflow for backend tests/lint and frontend tests/lint/build. It has not yet run on GitHub.
- Consolidated development requirements around the production requirements file.
- Updated compatible npm dependencies through `npm audit fix --ignore-scripts`, without a forced major-version change.
- Preserved the existing matching API imports while moving deterministic scoring into `matching_scoring.py`.
- Made embedding writes atomic on SQLite/PostgreSQL and restored failed sessions before optional embedding-error cleanup.
- Recognized Optional / Optional skills / Optional qualifications headers, including inline descriptions.
- Rejected blank normalized registration names and rendered API validation messages safely.
- Associated authentication labels with inputs; kept logout limited to authentication tokens.
- Added bounded refresh/session requests and an explicit reconnect/retry UI instead of indefinite automatic session retries.
- Kept one authentication guard around the workspace routes; removed unreachable legacy candidate pages and unused React/Vite template assets.
- Added list-load errors and retry controls; caught matching initialization errors and guarded same-job selection.
- Prepared free-hosting defaults: explicit keep-alive opt-in, manual health workflow, reproducible frontend build, configurable host URLs and CPU model dependencies. These are source changes only; live environment settings are unchanged.

## Verification

| Check | Result |
| --- | --- |
| Baseline backend suite | 258 passed |
| Reproduction | Six optional-header cases failed before the parser fix; full-suite run exposed the concurrent embedding / failed-session bug |
| Final backend suite | 272 passed in 88.88 seconds; no skips |
| Focused regression suite | 40 passed, covering CV parsing, upload flow, vector writes and worker failure recovery |
| Backend Ruff | Passed |
| Frontend TypeScript/Vite production build | Passed |
| Frontend ESLint | Passed |
| Frontend Node tests | 4 passed |
| Full npm audit, including development dependencies | 0 vulnerabilities after compatible updates; previously 7 moderate and 1 critical |
| Documentation links | No missing relative link targets in the four rewritten guides |
| YAML parse / Git whitespace check | Passed |

Backend tests ran on Python 3.12 with SQLite, rule parsing, hash embeddings and model downloads disabled. The PostgreSQL conflict-update path was not exercised against a separate PostgreSQL instance. A deployed PostgreSQL smoke check remains necessary before release.

### Browser checks

Used the Codex in-app browser, a separate local SQLite database, API port 8027 and Vite port 5197. No real applicant data or email was used.

Verified invalid login, blank-name validation, registration/login, job creation, synthetic TXT CV upload, matching and score explanations, repeated job selection, jobs/candidates error states when the API is stopped, session failure/retry/recovery, logout and redirect from a protected route.

The corrected job persists three required skills and Docker as optional; matching displays 3/3 required plus 1 optional skill. The numerical example is a software regression check using hash embeddings, not a model-quality measurement.

Screenshots are local ignored evidence under `logs/recruiter-quality-2026-12-10/`: `matching-corrected.jpg`, `jobs-offline.jpg`, and `session-outage.jpg`.

## Live state and free-only hosting

Verified Render identity: Jad Akil, `jadakeel05@gmail.com`. API `AI-recuriter` is a Free service in Frankfurt, running deployed commit `7d29d5b`. Its health endpoint returns `ok`. The readiness response reports working database, Redis and real MiniLM embeddings, but degraded production readiness because `LLM_PROVIDER=rule`.

Database `ai-recruiter-upwork-demo` is Free and available, expiring **15 December 2026 at 14:27 UTC**. Render's 30-day free database lifetime does not renew. Only the web-service free-hour allowance resets monthly. Standard outbound SMTP ports are blocked on Render Free, so the current Gmail SMTP invitation route cannot be assumed functional.

The user requires free services only and accepts cold starts. Proposed keeping the API/frontend and moving PostgreSQL to Neon Free; explained the data movement and its reason. The user has not approved that migration. Neon is signed out. No database, credentials or CVs were transferred, no new account was created, and no plan was upgraded.

## Release and resume point

1. Review this branch against deployed baseline `7d29d5b`; keep the 27 earlier commits distinct from this review's changes.
2. Publish/review the candidate and separately decide how to synchronize the default branch. Do not silently merge the older branch.
3. Resolve the free database before 15 December: an explicitly approved durable external free PostgreSQL service, or a Render-only plan that acknowledges database expiry and data migration.
4. Smoke-test the candidate against PostgreSQL before deploying. Recheck actual LLM, invitations, voice/video and production settings separately; they are not covered by the local UI checks.
5. Verify the chosen live frontend and backend commit, URLs, workspace isolation and uploaded-file persistence after release.

## Resource ownership and cleanup

Owned local API processes: 16952, 3160, 12620; Vite: 20120, 17344; temporary outage server: 5512. Earlier instances and the outage server were stopped before replacement. Final API PID 12620 and Vite PID 17344 were stopped; owned descendants were included. Verified zero owned processes and zero listeners on ports 8027/5197. All four task-owned browser tabs were closed. The temporary outage helper file was removed.

Only four task-owned browser tabs were opened: public frontend, health/readiness, local test app and Neon login. No WSL, Docker, Ollama, delegate relay, startup hook or persistent helper was started. PIDs above are historical evidence, not permission to terminate a later process with a reused PID. A final command-line/ownership scan found no task runtime and no task-port listeners; an unrelated application that reused an earlier PID was preserved.

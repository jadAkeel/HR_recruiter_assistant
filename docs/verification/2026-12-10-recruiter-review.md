# Recruiter-facing review — 10 December 2026

## Scope and source

Reviewed `jadAkeel/HR_recruiter_assistant`, its local source, public demo and current Render resources. Implementation is on `codex/recruiter-quality`, based on the previously deployed `7d29d5b`.

At review start, `main` was at `7e0176e`; the deployed code was already published on `codex/upwork-demo-readiness`, 27 commits ahead. After explicit user approval, `main` was fast-forwarded to verified release `da32fbf`, including those existing commits and this review's changes. Both live application deployments now use that release. A later documentation-only commit records these outcomes.

## Recruiter assessment

| Area | Finding | Current disposition |
| --- | --- | --- |
| First impression | Missing repository description/demo link; long README and generic Vite guide | GitHub metadata and published English project documentation updated |
| Technical explanation | Old docs overstated role management, refresh-token rotation, license and live AI readiness | Claims aligned with actual source and observed deployment |
| Code structure | Existing routes/services/models split is useful; scoring lived inside a large matching module; unused candidate pages and template assets remained | Pure scoring extracted with compatible imports; six unused files removed; shared API URL handling |
| Correctness | Optional skills treated as required; concurrent embedding inserts could fail; failed embedding transactions could poison a successful CV task | Regressions fixed and covered by tests |
| User experience | Session reconnection could retry forever; lists hid failures as empty results; same-job reselection could leave matching disabled | Explicit retry states and error reporting; routing still enforces authentication |
| Availability | Render Free API, temporary PostgreSQL, rule-based LLM configuration | Free-only hosting accepted; external database hosting declined; Render replacement remains outstanding |

The code has meaningful automated coverage and concrete domain rules. Removing decorative symbols alone would not establish maintainability. The remaining operational issues prevent calling this an always-available, fully verified AI demo.

## Changes

- Rewrote root, backend, frontend and deployment guides in English with verified capabilities, local commands and limits.
- Added a dependency/verification workflow for backend tests/lint and frontend tests/lint/build. Both GitHub verification jobs passed on final code revision `df32bcf`: [Actions run 48554669911](https://github.com/jadAkeel/HR_recruiter_assistant/actions/runs/48554669911). This includes the full suite, authentication changes and PostgreSQL migration/storage checks.
- Consolidated development requirements around the production requirements file.
- Updated compatible npm dependencies through `npm audit fix --ignore-scripts`, without a forced major-version change.
- Regenerated the lockfile with npm 11.21.3 to include platform-dependent WASI peers missing under older npm; fresh `npm ci` and Linux frontend CI pass.
- Selected the existing E4/E7/E9/F lint contract explicitly after Ruff expanded its defaults. Newer style recommendations are not silently treated as previously enforced checks.
- Corrected the legacy-data fixture to flush its referenced user before candidate insertion, retaining foreign-key validation and all assertions. Removed unsupported SQLite URI options; WAL remains configured by initialization.
- Preserved the existing matching API imports while moving deterministic scoring into `matching_scoring.py`.
- Made embedding writes atomic on SQLite/PostgreSQL and restored failed sessions before optional embedding-error cleanup.
- Recognized Optional / Optional skills / Optional qualifications headers, including inline descriptions.
- Rejected blank normalized registration names and rendered API validation messages safely.
- Reproduced bcrypt truncation accepting a different suffix after byte 72. New hashes use the existing Passlib bcrypt-sha256 handler; old hashes still verify and upgrade only after a successful login, with ASCII/Unicode and legacy-account regressions.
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
| Final backend suite | 276 passed in 82.87 seconds; no skips |
| Focused regression suite | 40 passed, covering CV parsing, upload flow, vector writes and worker failure recovery |
| Authentication regressions | 12 passed, including full-length Unicode passwords and legacy hash upgrade |
| Backend Ruff | Passed; project explicitly selects E4/E7/E9/F for consistent local/CI rules |
| Frontend TypeScript/Vite production build | Passed |
| Frontend ESLint | Passed |
| Frontend Node tests | 4 passed |
| Full npm audit, including development dependencies | 0 vulnerabilities after compatible updates; previously 7 moderate and 1 critical |
| Documentation links | No missing relative link targets in the four rewritten guides |
| YAML parse / Git whitespace check | Passed |

Backend tests ran on Python 3.12 with SQLite, rule parsing, hash embeddings and model downloads disabled. GitHub Actions provisioned a disposable PostgreSQL 16/pgvector service, applied all nine migrations and passed seven vector-store/CV-worker regressions on final code revision `df32bcf`. The complete 276-test suite, frontend checks and final authentication changes also passed. The container cleanup step succeeded.

### Browser checks

Used the Codex in-app browser, a separate local SQLite database, API port 8027 and Vite port 5197. No real applicant data or email was used.

Verified invalid login, blank-name validation, registration/login, job creation, synthetic TXT CV upload, matching and score explanations, repeated job selection, jobs/candidates error states when the API is stopped, session failure/retry/recovery, logout and redirect from a protected route.

The corrected job persists three required skills and Docker as optional; matching displays 3/3 required plus 1 optional skill. The numerical example is a software regression check using hash embeddings, not a model-quality measurement.

A synthetic matching preview is published at `docs/images/matching.jpg`. Additional screenshots are local ignored evidence under `logs/recruiter-quality-2026-12-10/`: `matching-corrected.jpg`, `jobs-offline.jpg`, and `session-outage.jpg`.

## Live state and free-only hosting

Verified Render identity: Jad Akil, `jadakeel05@gmail.com`. API `AI-recuriter` is a Free service in Frankfurt, running deployed commit `da32fbf`. Its health endpoint returns `ok`. The readiness response reports working database, Redis and real MiniLM embeddings, but returns HTTP 503 with degraded production readiness because `LLM_PROVIDER=rule`. This is an unresolved operational limitation, not a passing production-readiness check.

Database `ai-recruiter-upwork-demo` is Free and available, expiring **15 December 2026 at 14:27 UTC**. Render's 30-day free database lifetime does not renew. Only the web-service free-hour allowance resets monthly. Standard outbound SMTP ports are blocked on Render Free, so the current Gmail SMTP invitation route cannot be assumed functional.

The user requires free services and accepts cold starts. Backend and database remain on Render; the existing free frontend remains on Vercel. External database hosting was explicitly declined. No database, credentials or CVs were transferred, no new cloud account was created, and no plan was upgraded. A replacement Render database remains necessary before expiry for continued functionality, even if demo data is disposable.

## Approved release and live verification

The user explicitly approved merging into `main` and updating the demo. Main-branch verification passed for `da32fbf`: [Actions run 48556354034](https://github.com/jadAkeel/HR_recruiter_assistant/actions/runs/48556354034).

- Render service `srv-d8valpuq1p3s73e0eue0` previously referenced the old repository name. Its source was corrected to this canonical repository, retaining `main` and automatic deployment. Deployment `dep-dcdai1jncjis73a930c0` reached `live` at 13:32:14 UTC on 10 December 2026, with source commit `da32fbf`.
- Vercel project `jad12/ai-recruiter-assistant` was deployed through its existing verified owner account. Production deployment `dpl_4bu92XuQAG1ndYUPob4rE6bnS5iG` is ready, with source commit `da32fbf`.
- Stable frontend: [AI Recruiter Assistant](https://ai-recruiter-assistant-tau.vercel.app). API: [Render health](https://ai-recuriter-yoy5.onrender.com/api/v1/health).

Live checks used a clearly labeled synthetic test workspace and the repository's fictional Alex Engineer CV fixture. Verified blank-name rejection, registration, logout, login, rejection of an incorrect password suffix after byte 72, job creation, CV upload, matching, explanations, report generation and saved-report persistence after reload. The matching example scored 89.4% with real MiniLM embeddings, three required skills and Docker correctly optional. This demonstrates the software workflow, not model accuracy or hiring validity.

Completed all four questions of a public written interview without sending an invitation email. Answers advanced correctly, evaluation completed, and the completion result persisted after reload. Its rule-based score is not a validated assessment of candidate ability. Original CV download using `?download=true` matched the 381-byte fixture exactly. No browser console errors were observed in the tested report and interview flows.

Removed only the synthetic workspace's candidate and job through the scoped API, including their dependent match, report and interview records. Both lists were confirmed empty afterward. The labeled test login remains; no other users' data was modified. Screenshots remain in ignored local evidence: `live-matching.jpg`, `live-report.jpg`, and `live-interview.jpg`.

## Outstanding operational work

1. Prepare a Render-only free database replacement before 15 December, acknowledging its new 30-day lifetime and any data transfer/reset. External database providers are excluded. No replacement has been created in this release.
2. Keep the PostgreSQL checks as a release gate. A funded/configured LLM, SMTP invitations and voice/video remain unverified on the live free deployment. The readiness warning must remain visible until its actual dependency is resolved.
3. Free web-service cold starts and the temporary database prevent an always-available guarantee. The code review and current live smoke checks do not prove absence of all bugs.

## Readability follow-up

The user requested a deeper review of `hybrid_matcher.py` and `Matching.tsx` before moving to Civic_Twin. This follow-up is a behavior-preserving refactor based on `9996148`, prepared on `codex/recruiter-quality`; the earlier live-release checks above describe the deployed version, not this refactor.

### Responsibility boundaries

- `hybrid_matcher.py` decreased from 1,770 to 784 lines. It coordinates matching, scoring explanations and optional reranking. Job embedding, cached/batched candidate embedding, and semantic scoring are now named steps within this module; its main pipeline decreased from 201 to 106 lines.
- `matching_types.py` holds the four result dataclasses and their serializers, re-exported from the original module for existing callers.
- `skill_matching.py` checks explicit skills, taxonomy aliases, status/confidence limits and accepted recruiter feedback.
- `rag_skill_matching.py` owns bounded partial credit, evidence chunks and their existing per-run caches. It receives the embedder and two evidence callbacks, without inheritance or a general plugin framework.
- `Matching.tsx` decreased from 926 to 220 lines. It retains data loading, saved/fresh request coordination, result filtering, selection and pagination. Four adjacent components own input filters, candidate cards, shared ranking explanations and candidate previews; one small presentation module holds shared formatting/styles.

No dependencies, API response fields, score weights, confidence thresholds, database migrations or hosting configuration changed. The RAG test fixture now injects its stub embedder through the existing constructor and patches the extracted RAG owner; its assertions were retained.

### Verification of the local refactor

- Before refactoring: 276 backend tests and four existing frontend tests passed; frontend lint and production build passed.
- After the final backend extraction: **276 passed in 119.76 seconds**. The focused RAG suite also passed all 24 tests after adapting dependency injection.
- Frontend: **nine tests passed**, including five new checks that render the actual TSX for legacy score breakdowns, server contributions/penalties/caps, saved-candidate fallbacks, candidate previews and disabled matching controls. ESLint and the TypeScript/Vite production build passed.
- Exact pre/post payload comparison passed for seven candidate cases, their seven rerank adjustments, two RAG cases and the ranked pipeline. After extracting the embedding steps, full pipeline payloads also matched under hash mode, deterministic semantic vectors and a model-failure fallback.
- AST inspection confirmed all four result classes/serializers and nine scoring, explanation, cache-storage and rerank methods are structurally unchanged. Filter request conditions and parameter values are identical after relocation.
- Ruff, Git whitespace checks and README relative-link checks passed.

The Codex in-app browser was unavailable in this side conversation. No interactive browser check of this local refactor has been completed; React rendering tests do not establish click behavior, layout or download behavior. The earlier deployed-version browser evidence must not be presented as verification of this local refactor. No cloud deployment was performed for this follow-up.

All follow-up test commands exited. The rendering harness closes its Vite instance in its teardown and does not listen on an HTTP port. No application server, browser tab, Docker container or WSL distribution was started for this follow-up, and absence of the generated SQLite test database and its sidecar files was verified.

## Resource ownership and cleanup

Owned local API processes: 16952, 3160, 12620; Vite: 20120, 17344; temporary outage server: 5512. Earlier instances and the outage server were stopped before replacement. Final API PID 12620 and Vite PID 17344 were stopped; owned descendants were included. Verified zero owned processes and zero listeners on ports 8027/5197. All four task-owned browser tabs were closed. The temporary outage helper file was removed.

The four earlier task-owned browser tabs were closed. Three additional release-check tabs (published frontend, readiness and synthetic interview) were also closed after verification; the existing GitHub comparison tab was preserved. No WSL distribution, Docker engine, Ollama, delegate relay, startup hook or persistent helper was started. The Docker engine was already serving unrelated Artex containers. A task-owned local pgvector image pull was cancelled before creating a container; PostgreSQL verification instead ran in an ephemeral GitHub Actions service. The owned Docker CLI exited, no task-owned local container remains, and unrelated Artex containers were preserved. Temporary lockfile-repair and smoke-helper files were removed. PIDs above are historical evidence, not permission to terminate a later process with a reused PID. A final command-line/ownership scan found zero task runtimes and zero listeners on ports 8027/5197; an unrelated application that reused an earlier PID was preserved. User-authorized deployed product services remain running.

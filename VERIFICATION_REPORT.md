# Verification Report - FieldVision AI

**Rule followed:** only things that were actually run are reported as results. Anything else is listed under "Not verified".
Raw outputs are in [`docs/verification-logs/`](docs/verification-logs/).

## 0. Where this was tested (important)

Everything below ran in an **AI sandbox (Linux, 1 CPU core, about 4 GB RAM, no GPU, no camera, no browser, no Windows)**,
**not on your HP laptop**. Numbers from this sandbox are not your laptop's numbers.

| Item | Version actually used |
|---|---|
| Python | 3.12.16 |
| PostgreSQL | **18.7** (the pinned version was available, installed from conda-forge) |
| Redis | 7.0.15 (Linux) |
| Node / npm | 22.23.5 / 10.9.9 |
| PyTorch (CPU) | 2.14.1, installed from conda-forge (`pytorch-cpu`) because the PyTorch download site is blocked in the sandbox |
| Ultralytics / model | 8.4.216 / `yolov8n.pt` (downloaded at run time) |
| deep-sort-realtime | 1.3.2 |
| FastAPI / SQLAlchemy / psycopg | 0.165.0 / 2.0.58 / 3.3.9 |

Full list: `docs/verification-logs/00-environment.txt`.

## 1. Workspace inspection (execution step 1)

The sandbox workspace was **empty**: no existing project, no git repository, no config files, and **no `sources/` folder**.
Nothing existed to preserve, and no `sources/` folder was created or touched. I could not see your real workspace;
copy the project into your own folder and keep your `sources/` there as it is (this project never reads or writes it).

## 2. Commands run and what really happened

| # | Command | Result (real) | Log |
|---|---|---|---|
| 1 | `python -m app.db.migrate` on a **fresh** PostgreSQL 18.7 database | Applied `001_init.sql`, `002_retention.sql`; 5 tables and 14 indexes created | `01-migration.txt` |
| 2 | Same command again | "Nothing to apply" (safe to repeat) | `01-migration.txt` |
| 3 | `ruff check .` and `ruff format --check .` | All checks passed; 27 files formatted | `02-lint-types.txt` |
| 4 | `mypy app` | Success: no issues in 23 source files | `02-lint-types.txt` |
| 5 | `pytest -v` with PostgreSQL 18.7 + Redis | **32 passed** (17 unit + 15 integration), 0 failed | `03-backend-tests.txt` |
| 6 | `pytest -q` without a test database | 17 passed, 15 skipped (integration tests skip themselves with a reason) | `04-backend-tests-unit-only.txt` |
| 7 | `npm test` (Vitest + jsdom) | **9 passed** (trail logic, latency maths, formatting, 3 render tests of the App) | `05-frontend.txt` |
| 8 | `npm run build` | Built OK (JS 171.57 kB, 55.69 kB gzip) | `05-frontend.txt` |
| 9 | Smoke test, 1 feed, default tracker (`mobilenet`) | PASSED: bus and person detected, rows stored, CSV exported | `06-smoke-1-feed-mobilenet.txt` |
| 10 | Smoke test, 2 feeds at once, tracker `hist` | PASSED: both sessions completed, each with its own track IDs | `07-smoke-2-feeds-hist.txt` |
| 11 | Worker-crash test (worker killed with SIGKILL mid-session) | PASSED: supervisor restarted the worker, the session was restarted (restarts = 1) and completed | `08-worker-crash-recovery.txt` |
| 12 | API serving the built page, checked with curl | `/` 200, `/robots.txt` 200, `/sitemap.xml` 404 (no `PUBLIC_BASE_URL`, on purpose), `/api/nope` 404 JSON; security headers present | `09-serve-built-page.txt` |

What the 15 integration tests cover (all against real PostgreSQL + Redis): migrations repeatable; table constraints reject bad data
(confidence above 1, inverted or off-frame boxes, a second live session per source, file source without a path); retention function deletes old data and keeps new and live data;
source/session lifecycle (409 on a second start, stop, restart); RTSP, local camera and recording are refused by default; RTSP address check and password masking;
upload rules (type, size, "not really a video", random file name, file removed with source); browser-frame WebSocket with backpressure (queue stays at the limit, drops counted);
WebSocket tickets (required and single use); worker pipeline end to end with a stand-in detector (one object keeps one ID, trajectory stored and moving left to right, live messages and preview published,
CSV/JSON export, time-range filter); two feeds with isolated trackers; browser frames through a worker; recovery of orphaned sessions (restart, then fail after the limit); cleanup endpoint; health.

The 17 unit tests cover settings and privacy defaults, token check, rate limiter, password masking, frame packing, trajectory size limit, track filtering, colour-histogram features,
Deep SORT identity and state isolation, video reader (as-fast and real-time skipping), production-needs-token rule, robots/sitemap, 401 and security headers, 429.

## 3. Measured numbers (sandbox hardware: 1 CPU core, no GPU)

These come from the smoke tests and are measurements, not predictions for your laptop.
The sample video is a **simulated feed** (a still bus photo panned over 60 frames at 15 fps, 640x480), played in real-time mode, so slow processing means skipped frames.

| Run | Frames processed (of 60) | Rows stored | Track IDs | Mean detect time (YOLOv8n) | Worker FPS at the end* | Median server latency |
|---|---|---|---|---|---|---|
| 1 feed, tracker `mobilenet` | 21 | 88 | 1-5 | 71.1 ms | 5.38 | 179.3 ms |
| 2 feeds together, tracker `hist` | 26 and 27 | 108 and 116 | 1,2,3,5,7 and 1,2,3,5,6 | 71.6 ms | 8.06 | 72.7 ms |

\* Smoothed value from the last live message, not an average over the run.
"Server latency" = from reading the frame until the result is published (it includes waiting behind another feed).
The browser-side camera latency (send to result) is measured in the page, but **was not measured** because no browser or camera was available.

## 4. Problems found while testing, and fixed

1. **Deep SORT's MobileNet embedder crashed** (`No module named 'pkg_resources'`) with a new setuptools. Fixed by `setuptools<81` in `requirements.txt` (found by the first smoke test).
2. **First frame was very slow** (PyTorch warm-up), so a short video lost almost all its frames in real-time mode (feed 1 processed 1 of 60 frames). Fixed by a warm-up inference when a worker starts.
3. WebSocket handlers read settings from a global instead of the app, so a test with a token did not behave like production. Fixed (`app.state.settings`).
4. A global async Redis client could break across event loops. Fixed (a client per connection).
5. Lint/type errors found and fixed (blind `except`, line lengths, Redis `aclose` typing, OpenCV `VideoWriter.fourcc`).
6. One test checked a restarted session before the 20-second "pending" grace period passed. The test was corrected, not the code.

## 5. NOT verified (and why)

- **Windows 11 / PowerShell.** Every `.ps1` script, `winget` package name, PostgreSQL 18 on Windows, and the three Redis options on Windows were never run (no Windows here).
- **PyTorch CPU install from `download.pytorch.org`** and a clean `pip install -r backend/requirements-dev.txt` in a new virtual environment (the PyTorch site is blocked in the sandbox).
- **A real browser.** The camera (`getUserMedia`), drawing of boxes and trails, page layout, mobile layout, keyboard and screen-reader accessibility were **not** checked by eye or with an accessibility tool. Only the 3 render tests and the build ran.
  The browser-camera data path was tested with synthetic JPEG frames and a stand-in detector, **not** with a real camera and real YOLO.
- **RTSP / IP camera** and the **local OpenCV camera** (including the Windows `CAP_DSHOW` setting): code written, never run. No camera or RTSP server was available.
- **Recording** (`ALLOW_RECORDING=true`): the code path was not run. Only "off by default" and the 403 refusal were tested.
- **Your laptop's speed** (HP, i7-1255U): not measured. No FPS or latency figure for it exists yet.
- **GPU / CUDA** (`DEVICE=auto`): no GPU available.
- **More than one worker process with real YOLO** (`NUM_WORKERS` above 1): the sandbox has 1 core. Isolation was shown with 2 feeds in one worker.
- **Tunnels** (Cloudflare, ngrok), **VPS / Caddy / systemd**, **custom domain, DNS, certificates**: instructions only. `deploy/Caddyfile` and the systemd units were not run or syntax-checked.
- **Search engines:** `robots.txt` and `sitemap.xml` were checked locally only. Nothing was submitted to Google Search Console or Bing Webmaster Tools. No indexing result is known or promised.
- **Large uploads** (the 200 MB default), long-running stability (hours), load testing, and `npm audit` / security review of dependencies: not done.
- The automatic retention job ran once at supervisor start (deleted nothing); deletion logic itself is tested through `fv_cleanup`.

## 6. Known limitations

- CPU-only speed: expect a few frames per second per feed (see section 3 for the sandbox figures); extra feeds share the same CPU.
- RTSP untested. Free tunnels have limits and no uptime promise (random addresses, bandwidth and upload limits).
- Tracking IDs can switch under heavy occlusion (a normal Deep SORT limit). After a worker crash a session restarts and IDs start again.
- The rate limiter is in memory (one API process). RTSP passwords are masked in API output but stored as written in the database.

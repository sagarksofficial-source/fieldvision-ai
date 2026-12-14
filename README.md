# FieldVision AI

A web app for the final-year project **"Real-Time Multi-Object Detection and Tracking System"**.
It detects objects with **YOLOv8**, tracks them with **Deep SORT** (each object keeps an ID), and shows everything live in your browser.
Camera pictures are **not saved**. Only small metadata (time, class, confidence, ID, box position) goes into **PostgreSQL**.

> **Read this first: what was tested and what was not.**
> The code was built and tested by an AI assistant inside a Linux sandbox, not on your Windows laptop.
> See [`VERIFICATION_REPORT.md`](VERIFICATION_REPORT.md) for every command that was really run and every thing that was **not** verified
> (camera in a real browser, Windows, RTSP, tunnels, VPS, domains, search engines).
> Treat the Windows steps below as "should work, please confirm and report any error".

## What you get

| Part | Technology |
|---|---|
| Web page | React + Tailwind CSS (Vite), light theme with blue accents |
| API | Python 3.12, FastAPI. **It never runs the AI.** |
| AI workers | Separate Python processes: YOLOv8 (`yolov8n` by default) + Deep SORT (`deep-sort-realtime`) + OpenCV |
| Queue | Redis (lists, pub/sub). Why: see [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) |
| Database | PostgreSQL 18.x with SQL migrations ([`docs/DATABASE.md`](docs/DATABASE.md)) |

Video sources: laptop camera in the browser (`getUserMedia`), uploaded video files (several at once, as simulated cameras),
RTSP / IP camera (**off by default, untested without a real camera**), and a local-OpenCV camera fallback (off by default).

```
fieldvision-ai/
├─ backend/            Python: app/ (api, workers, db), migrations/, tests/
├─ frontend/           React + Tailwind page
├─ deploy/             Caddyfile, Cloudflare tunnel example, systemd units
├─ docs/               ARCHITECTURE.md, DATABASE.md
├─ scripts/            PowerShell helpers, smoke_test.py, crash_test.py, make_sample_video.py
├─ storage/            uploads/ and recordings/ (kept empty in git)
├─ .env.example        all settings, no secrets
└─ sources/            (yours: never touched by this project)
```

---

## 1. Install the tools (Windows 11, PowerShell)

Open **PowerShell** (not as administrator, unless an installer asks).

```powershell
winget install Python.Python.3.12
winget install OpenJS.NodeJS.LTS
winget install PostgreSQL.PostgreSQL.18
```

* If `PostgreSQL.PostgreSQL.18` is not found, download the Windows installer from <https://www.postgresql.org/download/windows/> and choose version 18.
  Remember the password you give to the `postgres` user.
* **Redis** does not run natively on Windows. Pick ONE:
  * Docker Desktop: `docker run -d --name fv-redis -p 6379:6379 redis:7`
  * WSL2: `wsl --install`, then inside Ubuntu: `sudo apt install redis-server` and `sudo service redis-server start`
  * Memurai Developer (a Redis-compatible server for Windows) from <https://www.memurai.com/>

Close and re-open PowerShell, then check:

```powershell
py -3.12 --version
node --version
```

## 2. Get the project and install packages

```powershell
cd C:\path\to\fieldvision-ai          # the folder that contains this README
.\scripts\setup.ps1
```

If PowerShell says *"running scripts is disabled"*:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

`setup.ps1` creates `.venv`, installs PyTorch (CPU), the Python packages, builds the web page, and creates `.env`.
It downloads a lot (PyTorch is large). The same steps by hand:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
pip install -r backend\requirements-dev.txt
cd frontend; npm install; npm run build; cd ..
Copy-Item .env.example .env
```

## 3. Create the database

```powershell
.\scripts\create-database.ps1 -Password "ChooseASimplePassword123"
```

It prints a `DATABASE_URL=...` line. Paste it into `.env` (replacing the existing `DATABASE_URL` line).
Use letters and numbers only in the password.

## 4. Configure

Open `.env` in VS Code. The important lines:

| Setting | Meaning |
|---|---|
| `DATABASE_URL` | the line from step 3 |
| `REDIS_URL` | `redis://localhost:6379/0` is right for the options in step 1 |
| `MODEL_NAME` | `yolov8n.pt` (fast). Bigger: `yolov8s.pt` (slower, more accurate) |
| `TRACKER_EMBEDDER` | `mobilenet` (standard Deep SORT) or `hist` (lighter, faster on CPU) |
| `DEVICE` | `cpu`, or `auto` to use an NVIDIA GPU if PyTorch can see one |
| `NUM_WORKERS`, `MAX_SESSIONS_PER_WORKER` | how many AI processes and how many feeds each handles |
| `QUEUE_MAX_FRAMES` | backpressure: how many frames may wait before old ones are dropped |
| `RTSP_ENABLED`, `LOCAL_CAMERA_ENABLED` | both `false` by default |
| `ALLOW_RECORDING` | `false` by default (raw video is never saved unless you turn this on **and** tick the box in the UI) |
| `RETENTION_DAYS` | delete stored metadata older than this (0 = never) |

Every setting is explained in `.env.example`.
Sign-in uses individual username and password accounts. The first account is created in the app after startup.

## 5. Run (3 PowerShell windows)

```powershell
# Window 1 - API (also applies database migrations first)
.\scripts\run-api.ps1

# Window 2 - AI workers (first start downloads yolov8n.pt, about 6 MB, needs internet)
.\scripts\run-workers.ps1

# Window 3 - only if you want live-reload development of the page:
.\scripts\run-frontend-dev.ps1        # then open http://localhost:5173
```

Without window 3, open **http://127.0.0.1:8000** (the API serves the page you built in step 2).
The camera works on `http://localhost` and `http://127.0.0.1`. For other laptops it needs **HTTPS** (see Deploy).

### First administrator account

The API applies database migrations when `run-api.ps1` starts. On the first visit to the app, it shows a one-time **Create administrator** screen. Choose a username (3–64 letters, numbers, dot, underscore, or hyphen) and a password of at least 12 characters. That account is the first admin. After setup, use the regular username-and-password sign-in screen; additional accounts and roles are managed from **Manage accounts** in the dashboard. The one-time setup endpoint closes as soon as the first account exists.

If you need to create the first admin without the browser, POST `{"username":"admin","password":"a-long-unique-password"}` as JSON to `/api/auth/bootstrap` after starting the API. Prefer the browser setup screen so the password is not saved in a shell command history.

Admins can add, upload, and delete sources, and create, remove, change roles, or reset passwords for accounts. Normal users can use the available sources, view live and stored detections, and export metadata.

## 6. Use it

1. Top bar: **Server, Database, Queue, Workers** should all be green. If *Workers* says 0 online, check window 2.
2. As admin, **Add source**: `Camera` (your laptop camera) or `Video file` (upload an `.mp4`). Normal users can run the available sources.
   No video? Make a sample: `python scripts\make_sample_video.py` (it pans over a bus photo; a simulated feed, not a real recording).
3. Press **Start**. Boxes, class names, confidence and a coloured ID appear; the coloured line is the trajectory.
4. Add several video files and press Start on each: they run at the same time, each with its own tracker. Click a source to switch the big view.
5. **Export metadata**: choose CSV or JSON, session, source and time range, then Download.
6. The numbers (FPS, detect time, latency, dropped frames) are measured live. "Latency" for the camera is measured in your browser (send → result).

## 7. Monitoring, analytics, and reports

The **Monitoring & analytics** dashboard is available to both roles after sign-in. Its values come from PostgreSQL detection, track, session, and zone-event rows, plus host counters measured by `psutil` (GPU values are returned only when `nvidia-smi` supplies measurements). It refreshes every 15 seconds and supports camera/date filters.

* **Overview and detections:** stored detection totals, class counts, confidence summaries/trends, event counts, and a searchable detection log. Classes come from the active model, so custom labels appear when that model emits them.
* **Camera status:** latest-session status, last-frame time, frame resolution, processed-frame count, latest-session uptime, and failure text. Admins can attach a location label and optional map coordinates. Stream bitrate is not currently instrumented.
* **Tracking and heatmaps:** stored track history, dwell duration, image-space direction/velocity, normalized 10 × 10 route summaries, and occupancy/movement/person/vehicle heatmaps. Track IDs only identify objects within one session. These are image coordinates; physical distance, speed, floor-area occupancy, and cross-camera re-identification need calibration or additional configured models.
* **Zones and events:** admins can configure normalized-coordinate lines and polygons for directional crossing counts, entry/exit events, restricted-area intrusion, and loitering. Existing feeds load zone configuration when they start; restart a feed after changing a zone. Users can view and acknowledge stored events. Failed-session, intrusion, and loitering alerts are generated from actual session/event records.
* **Reports and investigation:** date-range CSV, JSON, XLSX, and PDF metadata summaries; incident timeline; and playback only for sessions whose video recording was explicitly enabled and allowed. Frames are not saved separately.
* **Health and admin activity:** CPU, memory, disk, cumulative network counters, configured model/device, available GPU telemetry, and account/source/zone audit activity. The Admin tab also describes runtime settings that remain in `.env` and require a worker restart.

Several requested measures depend on data the current pipeline does not collect. Precision, recall, mAP, F1, MOTA, IDF1, HOTA, tracking accuracy, and model drift remain explicitly unavailable until a labeled evaluation workflow/baseline is configured. Crowd size/queue length, footfall/peak-hours reports, calibrated vehicle speed, lane/parking utilization, stream bitrate, full uptime history, alert delivery/response service, and cross-camera identity are not inferred from detection counts. They are not shown as fabricated scores. Vehicle counts use only detections labeled with supported vehicle class names. See the Dashboard limitations text for the exact reason.

Admin-only account/source/zone controls are enforced by FastAPI dependencies, not just hidden from the interface. Normal users may operate the sources they can access, view metadata, zones, events, and reports, and cannot create/delete accounts or sources or mutate zones. Recording remains opt-in under the existing privacy setting.

## Test

```powershell
cd backend
# unit tests only (no database needed):
..\.venv\Scripts\python.exe -m pytest -q
# all tests (needs PostgreSQL + Redis running and the test database from step 3):
$env:TEST_DATABASE_URL = "postgresql+psycopg://fieldvision:ChooseASimplePassword123@localhost:5432/fieldvision_test"
$env:TEST_REDIS_URL    = "redis://localhost:6379/15"
..\.venv\Scripts\python.exe -m pytest -q
..\.venv\Scripts\python.exe -m ruff check .      # style check
..\.venv\Scripts\python.exe -m mypy app          # type check
cd ..\frontend; npm test; npm run build          # page tests and build
cd ..
.\.venv\Scripts\python.exe scripts\smoke_test.py               # real end-to-end test with YOLOv8
.\.venv\Scripts\python.exe scripts\smoke_test.py --feeds 2     # two videos at the same time
.\.venv\Scripts\python.exe scripts\crash_test.py               # kills a worker and checks recovery
```

The analytics endpoints require the database migration files to be applied by `run-api.ps1`; see `docs/DATABASE.md` for the new event, zone, and audit tables.

(`.\scripts\run-tests.ps1` runs the checks in one go.) The smoke test needs PostgreSQL, Redis and internet (model download) and prints only numbers it measured.

## Deploy: a public HTTPS address

The camera in a browser needs **HTTPS** (except on localhost). Before going public, in `.env` set:

```
APP_ENV=production
PUBLIC_BASE_URL=https://the-address-people-will-use
TRUST_PROXY=true
```

Authentication always uses individual accounts. Rebuild the page (`cd frontend; npm run build`) so the API serves the current login screen on one port (8000). Use HTTPS for public access so passwords and session tokens are protected in transit.

### Option A: student laptop with a tunnel (free, temporary)

**Cloudflare quick tunnel** (no account needed for a random address):

```powershell
winget install Cloudflare.cloudflared
cloudflared tunnel --url http://localhost:8000
```

It prints an `https://something.trycloudflare.com` address. Open it on another laptop, create the first admin account if this is a new install, then sign in and allow the camera.

**ngrok** (free account needed):

```powershell
winget install ngrok.ngrok
ngrok config add-authtoken <YOUR-NGROK-TOKEN>
ngrok http 8000
```

Free tunnels have limits: random changing addresses, bandwidth or upload-size limits, no uptime promise, and your laptop must stay on.
Free tunnel upload limits may be smaller than `MAX_UPLOAD_MB`; check the provider's current limits.
Your laptop does all the AI work, so remote viewers see delay if the laptop is slow.

### Option B: VPS with automatic HTTPS (Caddy)

Not tested here. Outline for Ubuntu 24.04 (use a VPS with enough CPU: AI on a tiny VPS will be slow):

```bash
sudo apt update && sudo apt install -y python3.12-venv redis-server caddy git
# PostgreSQL 18 from the official PostgreSQL apt repository:
sudo apt install -y postgresql-common && sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh && sudo apt install -y postgresql-18
# copy the project to /opt/fieldvision-ai, then:
python3.12 -m venv .venv && .venv/bin/pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
.venv/bin/pip install -r backend/requirements.txt
cd frontend && npm install && npm run build && cd ..
# create the database and .env as in steps 3 and 4, then:
sudo cp deploy/fieldvision-api.service deploy/fieldvision-worker.service /etc/systemd/system/
sudo systemctl enable --now fieldvision-api fieldvision-worker
sudo cp deploy/Caddyfile /etc/caddy/Caddyfile     # edit the domain inside first
sudo systemctl reload caddy
```

Caddy gets and renews the HTTPS certificate itself. Open ports 80 and 443 on the VPS firewall.

### Custom domain (DNS, tunnel/proxy, certificate)

You must **buy or already own** a domain. Check availability and price at a registrar; nothing here assumes any name is free.

* **With a VPS + Caddy:** at your DNS provider create an `A` record `fieldvision.your-domain.example → <VPS IP>` (and `AAAA` for IPv6 if you have one).
  Wait until it resolves (`nslookup fieldvision.your-domain.example`), put the name in `deploy/Caddyfile`, reload Caddy. Caddy requests the certificate automatically.
* **With a Cloudflare named tunnel (laptop):** add the domain to a free Cloudflare account and switch the domain's nameservers as Cloudflare tells you, then:
  ```powershell
  cloudflared tunnel login
  cloudflared tunnel create fieldvision
  cloudflared tunnel route dns fieldvision fieldvision.your-domain.example
  cloudflared tunnel --config deploy\cloudflared-config.yml run fieldvision
  ```
  (edit the tunnel id and host name in `deploy/cloudflared-config.yml` first). Cloudflare provides the HTTPS certificate.
* **ngrok** custom domains are a paid feature (check ngrok's current plans).
* Finally set `PUBLIC_BASE_URL=https://fieldvision.your-domain.example` in `.env` and restart the API.

## Search-engine setup (SEO)

* Set `PUBLIC_BASE_URL=https://your-domain.example` after choosing the final HTTPS hostname, then restart the API. The app uses it for the canonical page URL, Open Graph URL, `robots.txt`, and `sitemap.xml`. The API only publishes those URLs when the configured base is a valid HTTPS origin. `robots.txt` allows the public homepage and blocks `/api/` and `/ws/`.
* Page title, description, Open Graph title/description, social card, and robots directives live in `frontend/index.html`. The canonical and Open Graph URL tags are filled from `PUBLIC_BASE_URL` when the API serves the built page. Rebuild after editing static page metadata.
* To use **Google Search Console**, you need a Google account and control of the domain's DNS:
  1. Open [Google Search Console](https://search.google.com/search-console) and add a **Domain** property for the root domain.
  2. Copy Google's verification TXT value into the domain's DNS records. Keep it there after verification. If you cannot edit DNS, use a URL-prefix property and one of its offered verification methods.
  3. Once HTTPS is live, visit `https://your-domain.example/robots.txt` and `https://your-domain.example/sitemap.xml` to confirm they load, then select the verified property in Search Console and submit `sitemap.xml` in the **Sitemaps** report.
  4. Use **URL Inspection** for the homepage and request indexing after Google can fetch it.
* Sitemap submission helps Google discover URLs but does not guarantee indexing or rankings. This app's dashboard requires sign-in, so Google can index the public login page and its metadata, not private detections or dashboard data. See Google's [sitemap guidance](https://developers.google.com/search/docs/crawling-indexing/sitemaps/build-sitemap) and [property setup](https://support.google.com/webmasters/answer/34592).
* **Bing Webmaster Tools** (<https://www.bing.com/webmasters>): add the site (you can import it from Search Console), verify, submit the same sitemap.
* **Indexing is not guaranteed and is not immediate.** It can take days or weeks, and a page that is only a login screen gives search engines very little to show.
  If you do not want this app listed at all, put `noindex` in the meta robots tag and `Disallow: /` in robots.txt (edit `backend/app/api/system.py`).

## What is needed before publishing

The repository has a Caddy HTTPS reverse-proxy example and a Cloudflare Tunnel example, but neither has a real hostname or tunnel ID yet. To make this site publicly reachable, provide one of the following setups:

* **VPS + Caddy:** an owned domain, a Linux VPS with enough CPU for the detector workload, DNS access for an A/AAAA record, SSH/deployment access, and firewall access to ports 80/443. The VPS and domain may have a cost depending on your providers.
* **Keep the project on your Windows computer + Cloudflare Tunnel:** an owned domain managed by Cloudflare, access to that Cloudflare account to create the named tunnel and DNS route, and the computer kept on with the API, Redis, and worker running. Cloudflare Tunnel is the network path; it does not make an offline computer available.

In either case, set the final HTTPS hostname in `PUBLIC_BASE_URL`, configure the matching Caddy hostname or Cloudflare tunnel ingress, and keep the project secrets (`DATABASE_URL`, and any camera credentials) on the host. No domain or hosting account has been purchased or configured by this project. Do not send passwords or API secrets in chat; use the host's secret or environment settings when deployment is ready.

## Security and privacy

* **Accounts:** passwords are stored as salted scrypt hashes, never plaintext. Successful sign-in creates a revocable 12-hour session; the browser keeps its bearer token in tab session storage. WebSockets use a one-time 30-second ticket, so the session token is never placed in a URL. Every protected endpoint checks the user's account and role on the backend.
* **CORS:** only the origins in `CORS_ORIGINS`. With one address (the API serves the page) no other origin is needed.
* **Uploads:** allowed extensions only (`ALLOWED_VIDEO_EXTENSIONS`), size limit (`MAX_UPLOAD_MB`, checked while streaming), the file must open as a video, stored under a random name.
* **Rate limit:** `RATE_LIMIT_PER_MINUTE` per client address for `/api/*` (kept in memory; one API process).
* **Headers:** `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy` (camera only for this site).
* **RTSP passwords** are hidden in the API output, but they are stored as written in the database. Use a camera account with minimal rights.
* **No raw video by default.** Frames are decoded in memory and thrown away. Recording is off, and needs `ALLOW_RECORDING=true` **and** a tick box when starting a feed.
  Uploaded test videos stay in `storage/uploads/` until you delete the source.
* **Camera privacy:** tell people when a camera is analysing them, collect only what you need, keep data only as long as needed (`RETENTION_DAYS`),
  and follow your college rules and local privacy law. This project does not identify people (no face recognition).

## Troubleshooting

| Problem | What to do |
|---|---|
| `.ps1 cannot be loaded because running scripts is disabled` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| `psql.exe not found` | pass `-PsqlPath "C:\Program Files\PostgreSQL\18\bin\psql.exe"` (check your folder) |
| `password authentication failed` / `connection refused` on port 5432 | PostgreSQL is not running, or the password in `DATABASE_URL` is wrong |
| `connection refused` on port 6379, or top bar says Queue is down | start Redis (Docker, WSL or Memurai, step 1) |
| Top bar: *Workers: 0 online* | start `.\scripts\run-workers.ps1` and watch its window for errors |
| `No module named 'pkg_resources'` | `pip install "setuptools<81"` (already in requirements.txt) |
| Worker cannot download `yolov8n.pt` | it needs internet on first start; or download it from the Ultralytics assets page and put it in `backend\` |
| *Camera permission was denied* | click the camera icon in the address bar and allow it |
| *The camera only works on https:// pages* | use `http://localhost:8000` on the same laptop, or an HTTPS tunnel/domain for others |
| Very low FPS | CPU-only is slow. Use `yolov8n.pt`, `TRACKER_EMBEDDER=hist`, `IMAGE_SIZE=480`, run fewer feeds, or use an NVIDIA GPU with `DEVICE=auto` |
| Uploaded video plays "too fast" or skips frames | by design in `FILE_PLAYBACK=realtime` (like a camera). Use `asfast` to process every frame |
| Sign-in fails | use the username and password created by an admin; after a password reset, sign in again |
| `429 Too many requests` | raise `RATE_LIMIT_PER_MINUTE` |
| Live results stop behind a tunnel | free tunnels sometimes drop WebSockets; the page reconnects by itself. Try again or use a VPS |
| `Port 8000 is already in use` | close the other program, or start uvicorn with `--port 8001` |
| `ALLOW_RECORDING` error when starting | recording is off on the server on purpose; set `ALLOW_RECORDING=true` and restart the API |

## Assumptions (choices made without asking)

* One live session per source (enforced by the database). Starting it again needs a stop first.
* Camera frames are sent as JPEG, at most 640 px wide, about 8 per second, and at most 4 waiting for a result.
* Only **confirmed** Deep SORT tracks are shown and stored (default: 3 hits). A track's class is the class of its latest matched detection.
* Boxes are stored as fractions of the frame. Timestamps are stored in UTC (`timestamptz`) and use the worker's clock at the moment the frame finished processing.
* `TRACKER_EMBEDDER=mobilenet` is the default (standard Deep SORT); `hist` is offered because it is lighter on a CPU.
* After a worker crash a session restarts from the beginning of a file, and tracking IDs start again (up to `MAX_SESSION_RESTARTS` times).
* Redis does not need persistence. If Redis restarts, running sessions are recovered by the supervisor.
* The local-OpenCV camera mode and RTSP are disabled by default so a public server never opens a camera by accident.
* Versions: see `VERIFICATION_REPORT.md` for what was really installed when testing (PostgreSQL 18.7 was available and used there).
* The API serves the built page itself, so one address (and one tunnel) is enough.

## Known limitations

* **CPU-only is slow.** Expect a few frames per second per feed on a laptop CPU; more feeds share the same CPU. No FPS figure for your laptop has been measured.
* **RTSP is untested** (no real camera was available). The Windows local-camera mode (`CAP_DSHOW`) is also untested.
* **Free tunnels** (Cloudflare quick tunnel, ngrok free) have limits and no uptime promise.
* The page was **not opened in a real browser** during testing; camera capture, drawing and layout are verified only through unit/render tests and the production build.
* The rate limiter is per process and in memory. Upload limits through a proxy or tunnel may be lower than `MAX_UPLOAD_MB`.
* Moving the camera or heavy occlusion makes tracking IDs switch (a normal limit of Deep SORT).

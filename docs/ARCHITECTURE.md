# Architecture

```
 Browser (React) ──HTTPS──►  FastAPI  ──jobs/frames──►  Redis  ◄──────  Worker processes
   │  camera frames (WebSocket, JPEG)   │  (never runs AI)      │          YOLOv8 + Deep SORT
   │◄── live results (WebSocket) ◄──────┴──── pub/sub ◄─────────┘          │
                                         │                                  ▼
                                         └──────── PostgreSQL ◄──── detections, tracks, sessions
```

## Who does what

- **API (`backend/app/main.py`)**: sources, sessions, control, export, auth, WebSockets. It never decodes video or runs inference.
  It receives camera frames from the browser, checks size and the JPEG marker, and hands them to Redis.
- **Redis**: the work queue (start jobs, a short frame queue per live camera), session ownership, stop flags, and the live result channel.
- **Workers (`backend/app/workers/`)**: pick up start jobs, read frames, run YOLOv8, run Deep SORT, write metadata to PostgreSQL in batches,
  publish live results. A worker can look after several sessions (`MAX_SESSIONS_PER_WORKER`), each with its **own tracker object**, so IDs never mix between feeds.
- **Supervisor (`python -m app.workers.main`)**: starts `NUM_WORKERS` worker processes, restarts any that die, puts the sessions of a dead worker
  back in the queue, and runs the retention cleanup.

## Why a Redis work queue (and not Celery, RQ or threads)

- Frames are a **stream**, not one-off tasks. Celery and RQ are made for "run this function once" jobs. Using them for 10 frames per second per camera adds delay and overhead.
- **Windows:** RQ needs `fork`, which Windows does not have. Celery on Windows only works in a limited mode. Our workers are plain Python processes started with `spawn`, which is how Windows starts processes, and they use only
  basic Redis commands (`LPUSH`, `LTRIM`, `RPOP`, `SET NX EX`, `PUBLISH`). That also works with older Redis ports for Windows.
  Redis itself does not run natively on Windows: use Docker, WSL2, or Memurai (README, step 1).
- **Isolation and crash handling are easy to see.** One session is owned by one worker (a key with a short lifetime that the worker refreshes). If the worker dies, the key expires, and the supervisor re-queues the session.

## Backpressure (dropping old frames)

- Browser camera: each camera has a Redis list that keeps only the newest `QUEUE_MAX_FRAMES` frames (`LPUSH` then `LTRIM`). If the worker is slow, older frames are dropped
  and counted. The browser also stops sending when more than 4 frames are waiting for a result, so it adapts to the server speed.
- Video file: in `realtime` mode the file is played like a camera. If processing is slower than the video, frames are skipped (counted as dropped). `FILE_PLAYBACK=asfast` processes every frame instead.
- RTSP / local camera: a background thread keeps only the newest frame.

## Lifecycle of a session

1. `POST /api/sessions` inserts a `pending` row (the unique index allows one live session per source) and pushes a job.
2. A worker pops the job, claims `fv:owner:<id>`, creates the reader and tracker, sets status `running`.
3. Every second the worker checks the stop flag and refreshes its ownership. `POST /api/sessions/<id>/stop` sets the flag; the worker saves everything and sets `stopped`.
4. A finished file becomes `completed`. A source that gives no picture for `RECONNECT_GIVE_UP_SECONDS` becomes `failed`.
5. If a worker disappears, after `OWNER_TTL_SECONDS` the supervisor restarts the session (up to `MAX_SESSION_RESTARTS`). Tracking IDs start again after a restart.

## Live results

The worker publishes one JSON message per processed frame to `fv:live:<session>` (only when someone is watching). It contains boxes as 0..1 fractions,
class, confidence, tracking ID, measured timings, and, for file/RTSP feeds, a small JPEG preview (never stored).
The browser measures round-trip latency for the camera itself with its own clock.

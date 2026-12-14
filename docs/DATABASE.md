# Database design

PostgreSQL 18.x. The SQL files in `backend/migrations/` are the source of truth. `backend/app/db/models.py` mirrors
them for queries. Apply migrations with `python -m app.db.migrate` (safe to run again and again).

## Tables

| Table | What it holds |
|---|---|
| `sources` | A camera or video file: name, kind (`browser`, `file`, `rtsp`, `local`), address or file path |
| `sessions` | One run of a source: status, model, confidence threshold, worker, frame size, frames processed, restarts, error, start/end time |
| `detections` | One row per tracked object per frame: time, session, source, frame number, **tracking ID**, class, **confidence**, **bounding box** |
| `tracks` | One row per tracking ID per session: first/last seen, number of frames, **trajectory** (JSON list of `[unix_seconds, x, y]`) |
| `zones` | Admin-defined normalized-coordinate polygons and crossing lines, including count, restricted-area, or loitering rules |
| `analytics_events` | Actual zone entry/exit, line-crossing, intrusion, and loitering events with optional acknowledgement metadata |
| `audit_logs` | Account/source/zone administrative actions; passwords and source credentials are not copied into audit details |
| `schema_migrations` | Which migration files were applied |

Migration `004_analytics.sql` adds camera location/map metadata and each session's last processed frame timestamp. Event/zone rows are generated from tracked object centroids in memory; source frames are not stored. Session recording continues to follow the existing explicit recording setting.

## Design choices (and why)

- **Boxes are stored as fractions of the frame (0 to 1).** They stay correct if the camera resolution changes and the
  browser can draw them at any size. A `CHECK` rejects boxes outside the frame or with zero size.
- **Only confirmed tracks are stored.** Deep SORT needs a few frames (`TRACKER_N_INIT`) to confirm an object, so flickering false
  alarms do not fill the table.
- **`source_id` is repeated in `detections`.** It avoids a join when you export "everything from this camera", at the cost of a few bytes per row.
- **Indexes:** `(session_id, ts)` for one session in time order, `(source_id, ts)` for one camera over a time range,
  `(session_id, track_id)` for one object's path, and a very small BRIN index on `ts` so the retention delete is cheap.
  Every extra index slows inserts a little, so there are only four.
- **One live session per source** is enforced by a unique partial index, so two clicks on "Start" cannot create two sessions.
- **Trajectories live in `tracks`, not recomputed from `detections`.** A track row is updated about once a second. The path is capped
  at 300 points: when it gets longer, every second point is dropped and the sampling step doubles, so memory and row size stay bounded.
- **Batch writes.** The worker collects rows and writes them every `DB_FLUSH_SECONDS` (default 1) in one transaction. One commit per frame would waste time.
- **No raw video in the database, and none on disk by default.** Uploaded test videos are kept in `storage/uploads/` until you delete the source.
  Recording an annotated video is opt-in (see README, Privacy).
- **`ON DELETE CASCADE`.** Deleting a source removes its sessions, detections and tracks.

## Retention / cleanup

`fv_cleanup(days)` (migration `002_retention.sql`) deletes detections and tracks older than N days and finished sessions older than N days.
Live sessions are never deleted.

- Automatic: set `RETENTION_DAYS=30` in `.env` (0 turns it off). The worker supervisor runs it every `RETENTION_INTERVAL_HOURS`.
- By hand: `python -m app.db.cleanup --days 30` or `SELECT * FROM fv_cleanup(30);`
- Through the API: `POST /api/maintenance/cleanup?days=30` (needs the access token).

## Growth estimate (a guide, not a measurement)

Each detection row is roughly 100 bytes plus indexes. A feed with 5 objects at 10 frames per second writes about 50 rows per second,
so plan for tens of millions of rows per week for a busy camera. Use retention, or export and delete, for long-running installs.
If a table gets very large, partition `detections` by month (the BRIN index and retention function make this easy to add later).

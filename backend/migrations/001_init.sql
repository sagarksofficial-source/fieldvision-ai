-- FieldVision AI - initial schema (PostgreSQL 16+, tested design target: 18.x)
-- Design notes are in docs/DATABASE.md

CREATE TABLE sources (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name              text        NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
    kind              text        NOT NULL CHECK (kind IN ('browser', 'file', 'rtsp', 'local')),
    uri               text,                      -- rtsp url, device index, or stored file path
    original_filename text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT sources_uri_required CHECK (kind = 'browser' OR uri IS NOT NULL)
);
CREATE INDEX sources_created_idx ON sources (created_at DESC);

CREATE TABLE sessions (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id        uuid        NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
    status           text        NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'running', 'stopping', 'stopped', 'completed', 'failed')),
    model_name       text        NOT NULL,
    conf_threshold   real        NOT NULL CHECK (conf_threshold >= 0 AND conf_threshold <= 1),
    record_video     boolean     NOT NULL DEFAULT false,
    worker_id        text,
    frame_width      integer     CHECK (frame_width > 0),
    frame_height     integer     CHECK (frame_height > 0),
    frames_processed bigint      NOT NULL DEFAULT 0 CHECK (frames_processed >= 0),
    restarts         integer     NOT NULL DEFAULT 0 CHECK (restarts >= 0),
    error            text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    started_at       timestamptz,
    ended_at         timestamptz,
    CONSTRAINT sessions_time_order CHECK (ended_at IS NULL OR started_at IS NULL OR ended_at >= started_at)
);
CREATE INDEX sessions_source_idx ON sessions (source_id, created_at DESC);
-- Small partial index: only the few live sessions, used by the worker supervisor.
CREATE INDEX sessions_active_idx ON sessions (status) WHERE status IN ('pending', 'running', 'stopping');
-- At most one live session per source (a second start is rejected by the database itself).
CREATE UNIQUE INDEX sessions_one_active_per_source
    ON sessions (source_id) WHERE status IN ('pending', 'running', 'stopping');

CREATE TABLE detections (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id  uuid             NOT NULL REFERENCES sessions (id) ON DELETE CASCADE,
    source_id   uuid             NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
    frame_index integer          NOT NULL CHECK (frame_index >= 0),
    ts          timestamptz      NOT NULL,
    track_id    integer          NOT NULL CHECK (track_id >= 0),
    class_id    smallint         NOT NULL CHECK (class_id >= 0),
    class_name  text             NOT NULL,
    confidence  real             NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    -- Bounding box as fractions of the frame (0..1) so it is independent of resolution.
    x1          real             NOT NULL CHECK (x1 >= 0 AND x1 <= 1),
    y1          real             NOT NULL CHECK (y1 >= 0 AND y1 <= 1),
    x2          real             NOT NULL CHECK (x2 >= 0 AND x2 <= 1),
    y2          real             NOT NULL CHECK (y2 >= 0 AND y2 <= 1),
    CONSTRAINT detections_box_order CHECK (x2 > x1 AND y2 > y1)
);
CREATE INDEX detections_session_ts_idx ON detections (session_id, ts);
CREATE INDEX detections_source_ts_idx  ON detections (source_id, ts);
CREATE INDEX detections_session_track_idx ON detections (session_id, track_id);
-- BRIN is tiny and perfect for "delete everything older than X" on append-only time data.
CREATE INDEX detections_ts_brin ON detections USING brin (ts);

CREATE TABLE tracks (
    session_id  uuid        NOT NULL REFERENCES sessions (id) ON DELETE CASCADE,
    track_id    integer     NOT NULL CHECK (track_id >= 0),
    source_id   uuid        NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
    class_name  text        NOT NULL,
    first_seen  timestamptz NOT NULL,
    last_seen   timestamptz NOT NULL,
    hits        integer     NOT NULL CHECK (hits >= 1),
    -- Trajectory: JSON array of [unix_seconds, centre_x, centre_y], centre as 0..1 fractions.
    trajectory  jsonb       NOT NULL DEFAULT '[]'::jsonb,
    PRIMARY KEY (session_id, track_id),
    CONSTRAINT tracks_time_order CHECK (last_seen >= first_seen),
    CONSTRAINT tracks_trajectory_is_array CHECK (jsonb_typeof(trajectory) = 'array')
);
CREATE INDEX tracks_source_seen_idx ON tracks (source_id, last_seen);

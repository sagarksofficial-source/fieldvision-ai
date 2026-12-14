ALTER TABLE sources
    ADD COLUMN location text,
    ADD COLUMN latitude double precision CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90),
    ADD COLUMN longitude double precision CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180);
ALTER TABLE sessions ADD COLUMN last_frame_at timestamptz;

CREATE TABLE zones (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id    uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    name         text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
    shape        text NOT NULL CHECK (shape IN ('polygon', 'line')),
    rule         text NOT NULL CHECK (rule IN ('count', 'restricted', 'loitering')),
    points       jsonb NOT NULL CHECK (jsonb_typeof(points) = 'array'),
    direction    text NOT NULL DEFAULT 'both' CHECK (direction IN ('both', 'a_to_b', 'b_to_a')),
    dwell_seconds integer NOT NULL DEFAULT 30 CHECK (dwell_seconds BETWEEN 1 AND 86400),
    enabled      boolean NOT NULL DEFAULT true,
    created_by   uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT zones_points_count CHECK (
        (shape = 'line' AND jsonb_array_length(points) = 2) OR
        (shape = 'polygon' AND jsonb_array_length(points) >= 3)
    )
);
CREATE INDEX zones_source_enabled_idx ON zones(source_id, enabled);

CREATE TABLE analytics_events (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id     uuid NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    session_id    uuid NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    zone_id       uuid REFERENCES zones(id) ON DELETE SET NULL,
    track_id      integer,
    kind          text NOT NULL,
    occurred_at   timestamptz NOT NULL DEFAULT now(),
    details       jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(details) = 'object'),
    acknowledged_by uuid REFERENCES users(id) ON DELETE SET NULL,
    acknowledged_at timestamptz
);
CREATE INDEX analytics_events_source_time_idx ON analytics_events(source_id, occurred_at DESC);
CREATE INDEX analytics_events_kind_time_idx ON analytics_events(kind, occurred_at DESC);

CREATE TABLE audit_logs (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     uuid REFERENCES users(id) ON DELETE SET NULL,
    username    text NOT NULL,
    action      text NOT NULL,
    entity_type text NOT NULL,
    entity_id   text,
    details     jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(details) = 'object'),
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_logs_created_idx ON audit_logs(created_at DESC);

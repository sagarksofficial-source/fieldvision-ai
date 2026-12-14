-- Retention / cleanup: removes old metadata. Call from SQL, the API, or the supervisor.
--   SELECT * FROM fv_cleanup(30);   -- delete data older than 30 days
CREATE OR REPLACE FUNCTION fv_cleanup(retention_days integer)
RETURNS TABLE (detections_deleted bigint, tracks_deleted bigint, sessions_deleted bigint)
LANGUAGE plpgsql
AS $$
DECLARE
    cutoff timestamptz;
BEGIN
    IF retention_days IS NULL OR retention_days < 1 THEN
        RAISE EXCEPTION 'retention_days must be at least 1';
    END IF;
    cutoff := now() - make_interval(days => retention_days);

    DELETE FROM detections WHERE ts < cutoff;
    GET DIAGNOSTICS detections_deleted = ROW_COUNT;

    DELETE FROM tracks WHERE last_seen < cutoff;
    GET DIAGNOSTICS tracks_deleted = ROW_COUNT;

    -- Only finished sessions are removed; live ones are never touched.
    DELETE FROM sessions
     WHERE status IN ('stopped', 'completed', 'failed')
       AND COALESCE(ended_at, created_at) < cutoff;
    GET DIAGNOSTICS sessions_deleted = ROW_COUNT;

    RETURN NEXT;
END;
$$;

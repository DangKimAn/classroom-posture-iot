ALTER TABLE posture_events
    ADD COLUMN IF NOT EXISTS occupant_id TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'posture_events_occupant_id_format'
          AND conrelid = 'posture_events'::regclass
    ) THEN
        ALTER TABLE posture_events
            ADD CONSTRAINT posture_events_occupant_id_format
            CHECK (occupant_id IS NULL OR occupant_id ~ '^[A-Za-z0-9_-]{1,32}$');
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS vision_heartbeats (
    source_id TEXT PRIMARY KEY CHECK (source_id = 'vision'),
    ts TIMESTAMPTZ NOT NULL,
    active_seat_ids TEXT[] NOT NULL DEFAULT '{}'
);

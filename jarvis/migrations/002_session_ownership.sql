-- NULL identifies sessions created by older instances without the lock protocol.
ALTER TABLE sessions ADD COLUMN owner_key bigint;
CREATE INDEX sessions_open_owned ON sessions (id)
    WHERE ended_at IS NULL AND owner_key IS NOT NULL;

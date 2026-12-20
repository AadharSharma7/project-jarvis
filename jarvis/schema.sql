CREATE TABLE IF NOT EXISTS profiles (
 id text PRIMARY KEY, config jsonb NOT NULL, is_default boolean NOT NULL DEFAULT false
);
CREATE UNIQUE INDEX IF NOT EXISTS one_default ON profiles(is_default) WHERE is_default;
INSERT INTO profiles VALUES
 ('simulator','{"provider":"local","model":"simulator","version":1,"voice":"en"}',true),
 ('openai','{"provider":"openai","model":"gpt-realtime-2.1","voice":"cedar","version":2,"transcription":"gpt-transcribe"}',false)
ON CONFLICT DO NOTHING;
UPDATE profiles SET config = config || '{"voice":"cedar","version":2}'::jsonb
WHERE id = 'openai' AND config @> '{"provider":"openai","voice":"marin","version":1}'::jsonb;
CREATE TABLE IF NOT EXISTS devices (
 id text PRIMARY KEY, owner_name text NOT NULL, capabilities text[] NOT NULL
);
INSERT INTO devices VALUES ('bench','local',ARRAY['set_lights','open_helmet','close_helmet','get_helmet_status']) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS sessions (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), profile_id text REFERENCES profiles,
 config jsonb NOT NULL, device_id text REFERENCES devices DEFAULT 'bench',
 started_at timestamptz NOT NULL DEFAULT now(), ended_at timestamptz
);
CREATE TABLE IF NOT EXISTS turns (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, session_id uuid NOT NULL REFERENCES sessions,
 started_at timestamptz NOT NULL DEFAULT now(), ended_at timestamptz,
 user_text text, assistant_text text, status text NOT NULL DEFAULT 'running', first_audio_ms integer
);
CREATE INDEX IF NOT EXISTS turns_session ON turns(session_id,id);
CREATE TABLE IF NOT EXISTS model_calls (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, turn_id bigint NOT NULL REFERENCES turns,
 provider text NOT NULL, model text NOT NULL, stage text NOT NULL,
 response_id text, started_at timestamptz NOT NULL DEFAULT now(), ended_at timestamptz,
 status text NOT NULL DEFAULT 'pending', usage jsonb, rates jsonb NOT NULL,
 calculated_usd numeric(20,10), UNIQUE(provider,response_id)
);
CREATE INDEX IF NOT EXISTS calls_turn ON model_calls(turn_id);
CREATE TABLE IF NOT EXISTS tool_executions (
 command_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), turn_id bigint NOT NULL REFERENCES turns,
 action text NOT NULL, arguments jsonb NOT NULL, result jsonb NOT NULL, created_at timestamptz DEFAULT now()
);
CREATE TABLE IF NOT EXISTS recordings (
 object_key text PRIMARY KEY, turn_id bigint NOT NULL REFERENCES turns, speaker text NOT NULL,
 sample_rate integer NOT NULL, expires_at timestamptz NOT NULL
);
ALTER TABLE recordings ADD COLUMN IF NOT EXISTS bucket text NOT NULL DEFAULT '';
ALTER TABLE recordings ADD COLUMN IF NOT EXISTS stored boolean NOT NULL DEFAULT true;
CREATE INDEX IF NOT EXISTS recordings_expiry ON recordings(expires_at);
CREATE OR REPLACE VIEW session_costs AS
SELECT s.id, coalesce(sum(c.calculated_usd),0) AS known_usd,
 count(c.id) FILTER (WHERE c.calculated_usd IS NULL) AS unpriced_calls, count(c.id) AS calls
FROM sessions s LEFT JOIN turns t ON t.session_id=s.id LEFT JOIN model_calls c ON c.turn_id=t.id GROUP BY s.id;

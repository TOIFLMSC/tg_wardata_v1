ALTER TABLE settings ADD COLUMN ledger_hash text NOT NULL DEFAULT '';
ALTER TABLE sources ADD COLUMN next_check timestamptz NOT NULL DEFAULT now(),
 ADD COLUMN checked timestamptz, ADD COLUMN high_water bigint NOT NULL DEFAULT 0;
CREATE TABLE rule_history(
 source_id bigint REFERENCES sources ON DELETE CASCADE, version int,
 rules jsonb NOT NULL, changed timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(source_id, version)
);
CREATE TABLE previews(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), handle text NOT NULL, origin text NOT NULL,
 external_id text, title text, error text, created timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE imports(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 source_id bigint NOT NULL REFERENCES sources ON DELETE CASCADE,
 token text NOT NULL UNIQUE, spec jsonb NOT NULL, rules jsonb NOT NULL,
 source_version int NOT NULL, grant_version int NOT NULL, version int NOT NULL DEFAULT 1,
 mode text NOT NULL, status text NOT NULL DEFAULT 'pending',
 started timestamptz NOT NULL DEFAULT now(), updated timestamptz NOT NULL DEFAULT now(),
 available_at timestamptz NOT NULL DEFAULT now(),
 before_id bigint NOT NULL DEFAULT 0, upper_id bigint, lower_id bigint NOT NULL DEFAULT 0,
 accepted int NOT NULL DEFAULT 0, counts jsonb NOT NULL DEFAULT '{}',
 reason text, retries int NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX one_live ON imports(source_id) WHERE mode='live' AND status IN ('pending','paused');
CREATE TABLE import_seen(
 run bigint REFERENCES imports ON DELETE CASCADE, external_key text, PRIMARY KEY(run,external_key)
);
CREATE TABLE throttle (
 key text PRIMARY KEY, until_at timestamptz NOT NULL
);
CREATE TABLE deliveries(
 source_id bigint REFERENCES sources ON DELETE CASCADE, mode text NOT NULL,
 observed timestamptz NOT NULL DEFAULT now(), outcome text NOT NULL,
 parts int NOT NULL, revision bigint REFERENCES revisions ON DELETE CASCADE
);
CREATE INDEX deliveries_time ON deliveries(observed);

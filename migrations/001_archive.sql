CREATE TABLE settings(
 id int PRIMARY KEY DEFAULT 1 CHECK(id=1),
 quota bigint NOT NULL DEFAULT 20000000000 CHECK(quota>0),
 epoch bigint NOT NULL DEFAULT 0
);
INSERT INTO settings DEFAULT VALUES;

CREATE TABLE sources(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 origin text NOT NULL CHECK(origin IN ('synthetic','telegram','publisher')),
 external_id text NOT NULL, title text NOT NULL, handle text,
 paused boolean DEFAULT true NOT NULL, hidden boolean DEFAULT false NOT NULL,
 revoked boolean DEFAULT false NOT NULL, version int DEFAULT 1 NOT NULL,
 grant_version int DEFAULT 1 NOT NULL, permissions text[] NOT NULL DEFAULT '{}',
 valid_until timestamptz, basis text,
 readers text[] NOT NULL DEFAULT '{}',
 rules jsonb NOT NULL DEFAULT '{}',
 UNIQUE(origin,external_id)
);
CREATE TABLE posts(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 source_id bigint NOT NULL REFERENCES sources,
 external_key text NOT NULL, published_at timestamptz NOT NULL,
 observed_at timestamptz NOT NULL DEFAULT now(),
 removed_at timestamptz, current_revision bigint, source_version timestamptz NOT NULL,
 hidden boolean NOT NULL DEFAULT false,
 UNIQUE(source_id,external_key)
);
CREATE INDEX posts_time ON posts(published_at,id);
CREATE INDEX source_time ON posts(source_id,published_at,id);

CREATE TABLE revisions(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 post_id bigint NOT NULL REFERENCES posts ON DELETE CASCADE,
 digest text NOT NULL, body text NOT NULL, parts jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 rule_version int NOT NULL, grant_version int NOT NULL,
 projection bigint, mode text NOT NULL
);
CREATE INDEX revisions_post ON revisions(post_id);
CREATE INDEX original_search ON revisions USING gin (body gin_trgm_ops);
CREATE TABLE projections(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 revision bigint NOT NULL REFERENCES revisions ON DELETE CASCADE,
 fields jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX projection_revision ON projections(revision);

CREATE TABLE jobs(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, kind text NOT NULL,
 source_id bigint REFERENCES sources, revision bigint REFERENCES revisions ON DELETE CASCADE,
 dedup text UNIQUE NOT NULL, payload jsonb NOT NULL DEFAULT '{}',
 status text NOT NULL DEFAULT 'pending', priority int NOT NULL DEFAULT 10,
 fence int NOT NULL DEFAULT 0, available_at timestamptz NOT NULL DEFAULT now(),
 lease_until timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
 finished_at timestamptz, reason text
);
CREATE INDEX ready_jobs ON jobs(priority,available_at,id) WHERE status IN ('pending','running');
CREATE INDEX jobs_revision ON jobs(revision);
CREATE TABLE attempts(
 job_id bigint REFERENCES jobs ON DELETE CASCADE, fence int, started timestamptz NOT NULL DEFAULT now(),
 finished timestamptz, result text, PRIMARY KEY(job_id,fence)
);
CREATE TABLE audit(
 at timestamptz NOT NULL DEFAULT now(), actor text NOT NULL, action text NOT NULL,
 object_id bigint, result text NOT NULL
);
CREATE SCHEMA monitor;
CREATE TABLE monitor.samples(
 bucket timestamptz PRIMARY KEY, measured timestamptz NOT NULL DEFAULT now(),
 metrics jsonb NOT NULL
);

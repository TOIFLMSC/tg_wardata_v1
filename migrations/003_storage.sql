ALTER TABLE settings ADD COLUMN cleanup boolean NOT NULL DEFAULT false,
 ADD COLUMN policy_version int NOT NULL DEFAULT 1;
CREATE TABLE blobs(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 source_id bigint NOT NULL REFERENCES sources, sha text NOT NULL,
 size bigint NOT NULL CHECK(size>0), mime text NOT NULL,
 received timestamptz NOT NULL DEFAULT now(),
 state text NOT NULL DEFAULT 'present', removed timestamptz,
 UNIQUE(source_id,sha)
);
CREATE TABLE assets(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 revision bigint NOT NULL REFERENCES revisions ON DELETE CASCADE,
 part bigint NOT NULL, kind text NOT NULL, expected bigint,
 state text NOT NULL DEFAULT 'pending', reason text, pinned boolean NOT NULL DEFAULT false,
 original bigint REFERENCES blobs, active bigint REFERENCES blobs,
 received timestamptz, switched timestamptz, thumb bytea,
 phash bit(64), descriptor vector(192), metadata jsonb NOT NULL DEFAULT '{}',
 compression text NOT NULL DEFAULT 'pending',
 UNIQUE(revision,part)
);
CREATE INDEX original_blob ON assets(original);
CREATE INDEX active_blob ON assets(active);
CREATE TABLE reservations(
 id uuid PRIMARY KEY, size bigint NOT NULL, until_at timestamptz NOT NULL
);
CREATE TABLE policies(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), actor text NOT NULL, version int NOT NULL,
 plan jsonb NOT NULL, expires timestamptz NOT NULL DEFAULT now()+interval '10 minutes'
);
CREATE TABLE storage_events(
 at timestamptz NOT NULL DEFAULT now(), mode text NOT NULL, delta bigint NOT NULL,
 reason text NOT NULL
);
CREATE INDEX storage_event_time ON storage_events(at);

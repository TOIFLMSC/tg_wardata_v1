CREATE TABLE segments(
 projection bigint REFERENCES projections ON DELETE CASCADE,
 field text, normalized text NOT NULL, translit text NOT NULL,
 stems text[] NOT NULL, PRIMARY KEY(projection,field)
);
CREATE INDEX segmented_stems ON segments USING gin(stems);
CREATE INDEX segmented_trigrams ON segments USING gin(translit gin_trgm_ops);
CREATE INDEX segmented_normalized ON segments USING gin(normalized gin_trgm_ops);
CREATE INDEX segmented_field ON segments(field,projection);
CREATE INDEX body_ru ON revisions USING gin(to_tsvector('russian',lower(body COLLATE pg_unicode_fast)));
CREATE INDEX body_en ON revisions USING gin(to_tsvector('english',lower(body COLLATE pg_unicode_fast)));
CREATE INDEX body_simple ON revisions USING gin(to_tsvector('simple',lower(body COLLATE pg_unicode_fast)));
CREATE INDEX projection_fields ON projections USING gin(fields jsonb_path_ops);

CREATE TABLE selections(
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), owner_name text NOT NULL,
 request_key text NOT NULL, request_hash text NOT NULL, page_size int NOT NULL,
 as_of timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL DEFAULT now()+interval '24 hours',
 state text NOT NULL DEFAULT 'building', coverage jsonb NOT NULL DEFAULT '{}',
 counts jsonb NOT NULL DEFAULT '{}', epoch bigint NOT NULL, source_ids bigint[] NOT NULL DEFAULT '{}',
 UNIQUE(owner_name,request_key)
);
CREATE TABLE selection_items(
 selection uuid REFERENCES selections ON DELETE CASCADE, ordinal int NOT NULL,
 post_id bigint REFERENCES posts ON DELETE CASCADE, revision bigint REFERENCES revisions ON DELETE CASCADE,
 projection bigint REFERENCES projections ON DELETE CASCADE, decision text NOT NULL, matched jsonb NOT NULL,
 published_at timestamptz NOT NULL, removed_at timestamptz, PRIMARY KEY(selection,ordinal),
 UNIQUE(selection,post_id)
);
CREATE INDEX page ON selection_items(selection,decision,ordinal);
CREATE TABLE received(
 selection uuid REFERENCES selections ON DELETE CASCADE, ordinal int,
 sent timestamptz NOT NULL DEFAULT now(), acknowledged timestamptz,
 PRIMARY KEY(selection,ordinal)
);
CREATE TABLE monitor.queries(
 at timestamptz NOT NULL DEFAULT now(), kind text NOT NULL, duration_ms float NOT NULL,
 hits int, status text NOT NULL
);
CREATE INDEX query_time ON monitor.queries(at);

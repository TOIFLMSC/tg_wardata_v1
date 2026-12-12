CREATE TABLE model_versions(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 stage text NOT NULL, provider text NOT NULL, model text NOT NULL,
 config jsonb NOT NULL, active boolean NOT NULL DEFAULT true, changed timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX one_model ON model_versions(stage) WHERE active;
INSERT INTO model_versions(stage,provider,model,config)
 SELECT stage,'local',CASE WHEN stage='image_index' THEN 'clip-vit-base-patch32' ELSE 'basic' END,'{}'
 FROM unnest('{text,photo,video,audio,image_index,embedding}'::text[]) stage;
ALTER TABLE settings ADD COLUMN daily_usd numeric(12,6) DEFAULT 0 NOT NULL,
 ADD COLUMN quality_approved boolean NOT NULL DEFAULT false;
CREATE TABLE usage(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, job bigint, attempt int,
 model_version bigint REFERENCES model_versions, started timestamptz NOT NULL DEFAULT now(),
 finished timestamptz, request_id text UNIQUE, status text NOT NULL DEFAULT 'sending',
 input_tokens int, cached_tokens int, output_tokens int, seconds float, images int,
 estimate numeric(12,6) NOT NULL, amount numeric(12,6), UNIQUE(job,attempt)
);
CREATE TABLE layers(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 revision bigint NOT NULL REFERENCES revisions ON DELETE CASCADE,
 stage text NOT NULL, asset bigint REFERENCES assets ON DELETE CASCADE,
 version bigint NOT NULL REFERENCES model_versions, job bigint UNIQUE REFERENCES jobs ON DELETE CASCADE,
 result jsonb NOT NULL, state text NOT NULL, created timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX layer_by_revision ON layers(revision,stage,asset,id DESC);
CREATE TABLE lexicon(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, kind text NOT NULL,
 canonical text NOT NULL, aliases text[] NOT NULL DEFAULT '{}', active boolean NOT NULL DEFAULT true,
 previous bigint REFERENCES lexicon, changed timestamptz NOT NULL DEFAULT now()
);
INSERT INTO lexicon(kind,canonical,aliases) VALUES('terms','выставка','{экспозиция,exhibition}'),
 ('terms','музей','{museum}'),('terms','кино','{кинематограф,cinema}');
CREATE TABLE corrections(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, revision bigint REFERENCES revisions ON DELETE CASCADE,
 field text NOT NULL, value text NOT NULL, replacement text NOT NULL, changed timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE assets ADD COLUMN visual vector(512), ADD COLUMN quality jsonb;
CREATE TABLE frames(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, asset bigint NOT NULL REFERENCES assets ON DELETE CASCADE,
 ms int NOT NULL, thumb bytea NOT NULL,phash bit(64),visual vector(512), UNIQUE(asset,ms)
);
ALTER TABLE projections ADD COLUMN semantic vector(1536);

CREATE TABLE monitor.alerts(
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 code text NOT NULL, started timestamptz NOT NULL DEFAULT now(),
 seen timestamptz NOT NULL DEFAULT now(), resolved timestamptz
);
CREATE UNIQUE INDEX one_open ON monitor.alerts(code) WHERE resolved IS NULL;
CREATE TABLE monitor.rollups(
 unit text NOT NULL, bucket timestamptz NOT NULL, observations bigint NOT NULL,
 metrics jsonb NOT NULL, peak_pending int, peak_used bigint,
 PRIMARY KEY(unit,bucket)
);
CREATE TABLE monitor.copies(
 copied timestamptz PRIMARY KEY DEFAULT now(), files bigint NOT NULL, bytes bigint NOT NULL
);
CREATE VIEW monitor.timeline AS
 SELECT bucket,metrics,1::bigint observations FROM monitor.samples
 UNION ALL SELECT bucket,metrics,observations FROM monitor.rollups WHERE unit='hour'
 AND bucket<date_trunc('hour',now()-interval '14 days','UTC')
 AND NOT EXISTS (SELECT 1 FROM monitor.samples m WHERE m.bucket>=monitor.rollups.bucket
                  AND m.bucket<monitor.rollups.bucket+interval '1 hour');

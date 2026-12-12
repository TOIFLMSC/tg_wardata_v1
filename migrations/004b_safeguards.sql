UPDATE settings SET cleanup=false WHERE NOT quality_approved;
ALTER TABLE usage ALTER COLUMN amount TYPE numeric(20,12);
ALTER TABLE usage ADD COLUMN segment int;
CREATE TABLE checkpoints(
 job bigint REFERENCES jobs ON DELETE CASCADE, segment int NOT NULL,
 result jsonb NOT NULL, PRIMARY KEY(job,segment)
);

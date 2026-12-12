-- Explicit opt-in. Existing sources retain their original scope, expiry and pause state.
ALTER TABLE sources ADD COLUMN managed_collection boolean NOT NULL DEFAULT false;

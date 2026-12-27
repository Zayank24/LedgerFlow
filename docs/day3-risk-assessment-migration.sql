-- Store the primary risk explanation so rejected idempotent replays can return
-- the same structured reason as the original request.

BEGIN;

ALTER TABLE risk_assessments
    ADD COLUMN IF NOT EXISTS reason_code VARCHAR(64);

ALTER TABLE risk_assessments
    ADD COLUMN IF NOT EXISTS reason_message VARCHAR(1000);

COMMIT;

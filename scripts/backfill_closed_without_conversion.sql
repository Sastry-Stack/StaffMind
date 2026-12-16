-- One-off backfill: rescue leads stranded by the old close-without-conversion
-- semantics.
--
-- Context: prior to the fix in src/services/lead_service.py,
-- close_without_conversion soft-deleted the lead (is_deleted=TRUE) but left
-- `status` untouched. The leads list filter, even with include_terminal=true,
-- only resurrects soft-deleted rows whose status is in (converted,
-- disqualified) — so any close-without-conversion lead whose status was, say,
-- 'attempting_contact' was hidden from every UI surface forever.
--
-- This script flips those orphaned rows to status='disqualified' so they
-- appear under Leads → Disqualified (matching the new service behaviour).
-- It also writes a matching NOTE activity on the lead's timeline using the
-- close-without-conversion reason, so the closure rationale is visible
-- alongside the lead.
--
-- Idempotent: the WHERE clauses select only orphaned rows; the activity
-- insert NOT EXISTS-guards on subject+lead_id. Safe to re-run.
--
-- Usage (host):
--   docker compose exec -T postgres psql -U pinacca -d staffmind \
--     < scripts/backfill_closed_without_conversion.sql

BEGIN;

-- 1) Flip status on the stuck leads.
WITH flipped AS (
    UPDATE leads
       SET status = 'disqualified'
     WHERE is_deleted = TRUE
       AND close_without_conversion_reason IS NOT NULL
       AND status NOT IN ('converted', 'disqualified')
    RETURNING id, org_id, close_without_conversion_reason, deleted_at
)
SELECT count(*) AS leads_flipped FROM flipped;

-- 2) Surface the closure as a NOTE activity on the lead's timeline (same
--    shape as the gate-decision backfill). Idempotent on subject+lead_id.
WITH inserted AS (
    INSERT INTO activities (
        id, org_id, activity_type, occurred_at, subject, body, lead_id,
        extracted_by_agent, created_at, updated_at
    )
    SELECT
        uuid_generate_v4(),
        l.org_id,
        'note'::activity_type_enum,
        COALESCE(l.deleted_at, now()),
        'Lead closed without conversion',
        NULLIF(l.close_without_conversion_reason, ''),
        l.id,
        false,
        COALESCE(l.deleted_at, now()),
        COALESCE(l.deleted_at, now())
    FROM leads l
    WHERE l.close_without_conversion_reason IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM activities act
          WHERE act.lead_id = l.id
            AND act.subject = 'Lead closed without conversion'
      )
    RETURNING id
)
SELECT count(*) AS activities_inserted FROM inserted;

COMMIT;

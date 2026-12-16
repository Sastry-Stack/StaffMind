-- One-off backfill: surface historical MQL/SQL gate decisions on the
-- Activity Timeline.
--
-- Context: prior to commit e6f7c70, MQL/SQL approve/reject only wrote to
-- audit_logs.context (no UI surface). New gate events write a parallel
-- NOTE activity on the lead. This script does the same for the historical
-- audit rows so older leads also show their gate decisions on the timeline.
--
-- Idempotent: skips any audit row that already has a matching activity
-- (matched on lead_id + subject + occurred_at within ±5 seconds). Safe to
-- re-run; safe to apply to environments that already have the new code.
--
-- Usage (host):
--   docker compose exec -T postgres psql -U pinacca -d staffmind \
--     -f /repo/scripts/backfill_gate_activities.sql
-- or pipe stdin:
--   docker compose exec -T postgres psql -U pinacca -d staffmind \
--     < scripts/backfill_gate_activities.sql

BEGIN;

WITH inserted AS (
    INSERT INTO activities (
        id, org_id, activity_type, occurred_at, subject, body, lead_id,
        extracted_by_agent, created_at, updated_at
    )
    SELECT
        uuid_generate_v4(),
        a.org_id,
        'note'::activity_type_enum,
        a.created_at,
        CASE a.action
            WHEN 'lead.mql_approved' THEN 'MQL approved'
            WHEN 'lead.mql_rejected' THEN 'MQL rejected'
            WHEN 'lead.sql_approved' THEN 'SQL approved'
            WHEN 'lead.sql_rejected' THEN 'SQL rejected'
        END,
        -- Approves carry the user's rationale; rejects carry a reason. Pull
        -- whichever is present; treat empty strings as NULL.
        COALESCE(
            NULLIF(a.context->>'rationale', ''),
            NULLIF(a.context->>'reason', '')
        ),
        a.entity_id,
        false,
        a.created_at,
        a.created_at
    FROM audit_logs a
    WHERE a.action IN (
            'lead.mql_approved',
            'lead.mql_rejected',
            'lead.sql_approved',
            'lead.sql_rejected'
        )
      AND a.entity_id IS NOT NULL
      -- Ensure the lead still exists (soft-deleted is fine; hard-deleted
      -- via cascade would have removed the audit row already).
      AND EXISTS (SELECT 1 FROM leads l WHERE l.id = a.entity_id)
      -- Idempotency: skip audit rows already mirrored as activities.
      AND NOT EXISTS (
          SELECT 1 FROM activities act
          WHERE act.lead_id = a.entity_id
            AND act.subject = CASE a.action
                WHEN 'lead.mql_approved' THEN 'MQL approved'
                WHEN 'lead.mql_rejected' THEN 'MQL rejected'
                WHEN 'lead.sql_approved' THEN 'SQL approved'
                WHEN 'lead.sql_rejected' THEN 'SQL rejected'
            END
            AND act.occurred_at BETWEEN a.created_at - interval '5 seconds'
                                    AND a.created_at + interval '5 seconds'
      )
    RETURNING id
)
SELECT count(*) AS activities_inserted FROM inserted;

COMMIT;

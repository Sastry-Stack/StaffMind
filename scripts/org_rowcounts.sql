-- Per-org row counts for every tenant table. The Phase-gate artefact:
-- run before and after a migration; a diff outside the stated intent is a defect.
SELECT o.slug, c.relname AS table_name, x.n
FROM organizations o
CROSS JOIN LATERAL (
  SELECT c.oid, c.relname FROM pg_class c
  JOIN pg_namespace ns ON ns.oid = c.relnamespace AND ns.nspname = 'public'
  JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'org_id' AND NOT a.attisdropped
  WHERE c.relkind = 'r'
) c
CROSS JOIN LATERAL (
  SELECT (xpath('/row/c/text()',
    query_to_xml(format('SELECT count(*) AS c FROM %I WHERE org_id = %L', c.relname, o.id),
                 false, true, '')))[1]::text::bigint AS n
) x
WHERE x.n > 0
ORDER BY o.slug, c.relname;

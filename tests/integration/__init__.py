"""Live-Postgres integration tests.

These tests run only when `INTEGRATION_DB_URL` is set and points at a
real Postgres 16 with pgvector, pg_trgm, uuid-ossp. CI provides this via
the `postgres` service in .github/workflows/ci.yml.

Local dev:
    export INTEGRATION_DB_URL="postgresql+asyncpg://pinacca:dev_change_me@localhost:5432/staffmind_test"
    make migrate    # against the test DB
    pytest tests/integration/

These tests are intentionally slower than the unit suite. They are
gated by `@pytest.mark.integration` so `pytest -m "not integration"`
still runs fast.

Spec: ../staffmind-spec/CLAUDE.md §Limits Disclosure §E.1.
"""

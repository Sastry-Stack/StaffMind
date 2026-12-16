#!/usr/bin/env bash
# Gate runner. Vars are extracted individually: sourcing .env breaks on line
# 135 (unquoted parens), which once left the suite with no DB and all errors.
cd /c/Users/Sreyas/Desktop/StaffMind
for v in DATABASE_URL REDIS_URL SECRET_KEY AZURE_STORAGE_CONNECTION_STRING; do
  val=$(grep -m1 "^${v}=" .env 2>/dev/null | cut -d= -f2-)
  [ -n "$val" ] && export "$v=$val"
done
export TESTING=1
# Integration tests auto-skip unless this is set (tests/integration/conftest.py).
# It is NOT in .env; CI supplies it as PG_URL_ASYNC. Derive it.
export INTEGRATION_DB_URL="${INTEGRATION_DB_URL:-$DATABASE_URL}"
out="$1"
python -m pytest -p no:randomly -q --cov=src --cov-report=term 2>&1 | tail -60 > "$out"
echo "EXIT=$?" >> "$out"

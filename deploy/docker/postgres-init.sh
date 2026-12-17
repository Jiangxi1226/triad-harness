#!/bin/bash
# PostgreSQL 首次初始化：创建受行级安全约束的运行账号（与 PLATFORM_DATABASE_URL 一致）。
set -euo pipefail
: "${AGENT_APP_PASSWORD:?AGENT_APP_PASSWORD 未设置}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    DO \$\$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_app') THEN
            CREATE ROLE agent_app LOGIN PASSWORD '${AGENT_APP_PASSWORD}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
        END IF;
    END
    \$\$;
    REVOKE ALL ON DATABASE agent_platform FROM PUBLIC;
    GRANT CONNECT, TEMP ON DATABASE agent_platform TO agent_app;
EOSQL

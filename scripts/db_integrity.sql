-- Stockwright database integrity check (docs/operations/RELIABILITY.md §4, RUNBOOK).
--
-- Read-only. Run it as the PostgreSQL superuser: tenant tables FORCE row-level security, so any other role
-- (the schema owner included) would see no tenant rows and report a clean database. It refuses otherwise.
--
--   psql -v ON_ERROR_STOP=1 -U postgres -d stockwright -f scripts/db_integrity.sql
--   # in the compose stack (the file is read from the host through stdin):
--   docker compose -f deploy/docker-compose.yml exec -T postgres \
--       psql -v ON_ERROR_STOP=1 -U postgres -d stockwright < scripts/db_integrity.sql
--
-- Every check prints one line: "ok", "WARN" (needs a look, not necessarily damage) or "FAIL". Any FAIL ends
-- with an error (SQLSTATE P0001), so psql exits with status 3 under ON_ERROR_STOP; otherwise it exits 0.
-- Checks cover what foreign keys and CHECK constraints cannot: structural drift (primary keys, row-level
-- security, invalid constraints and indexes, role privileges) and references held in JSON or by convention.

BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;

DO $integrity$
DECLARE
    -- Platform tables that carry org_id but are not row-level-security tenant tables (ARCHITECTURE §4.1).
    platform_org_tables CONSTANT text[] := ARRAY[
        'api_keys', 'audit_log', 'jobs', 'memberships', 'one_time_tokens', 'subscriptions', 'usage'
    ];
    expected_policy CONSTANT text :=
        '(org_id = (NULLIF(current_setting(''app.org_id''::text, true), ''''::text))::uuid)';
    check_row record;
    violations bigint;
    failures int := 0;
    warnings int := 0;
BEGIN
    IF NOT (SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user) THEN
        RAISE EXCEPTION 'run the integrity check as a superuser: % would not see tenant rows', current_user
            USING ERRCODE = '42501';
    END IF;

    FOR check_row IN
        SELECT * FROM (VALUES
        -- Structure -------------------------------------------------------------------------------------
        ('FAIL', 'schema.migrated',
         'alembic_version must hold exactly one revision',
         $q$SELECT CASE WHEN to_regclass('public.alembic_version') IS NULL THEN 1
                        ELSE (SELECT abs(count(*) - 1) FROM public.alembic_version) END$q$),
        ('FAIL', 'schema.primary_keys',
         'tables without a primary key',
         $q$SELECT count(*) FROM pg_class c
             WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')
               AND NOT EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conrelid = c.oid AND k.contype = 'p')$q$),
        ('FAIL', 'schema.tenant_rls',
         'tables with org_id (other than the platform tables) without ENABLE and FORCE row-level security',
         format($q$SELECT count(*) FROM pg_class c
             WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
               AND c.relname <> ALL (%L::text[])
               AND EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attname = 'org_id'
                                                         AND NOT a.attisdropped)
               AND NOT (c.relrowsecurity AND c.relforcerowsecurity)$q$, platform_org_tables)),
        ('FAIL', 'schema.tenant_policy',
         'tenant tables without exactly one tenant_isolation policy (ALL commands, USING and WITH CHECK on app.org_id)',
         format($q$SELECT count(*) FROM pg_class c
             WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' AND (
                   (c.relname <> ALL (%L::text[])
                    AND EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid
                                   AND a.attname = 'org_id' AND NOT a.attisdropped)
                    AND (SELECT count(*) FROM pg_policies p
                          WHERE p.schemaname = 'public' AND p.tablename = c.relname) <> 1)
                OR EXISTS (SELECT 1 FROM pg_policies p
                            WHERE p.schemaname = 'public' AND p.tablename = c.relname
                              AND NOT (p.policyname = 'tenant_isolation' AND p.cmd = 'ALL'
                                       AND p.permissive = 'PERMISSIVE'
                                       AND p.qual = %L AND p.with_check = %L)))$q$,
                platform_org_tables, expected_policy, expected_policy)),
        ('FAIL', 'schema.platform_rls',
         'platform tables with row-level security switched on (services scope them explicitly)',
         format($q$SELECT count(*) FROM pg_class c
             WHERE c.relnamespace = 'public'::regnamespace AND c.relname = ANY (%L::text[])
               AND (c.relrowsecurity OR c.relforcerowsecurity)$q$, platform_org_tables)),
        ('FAIL', 'schema.constraints_validated',
         'constraints created NOT VALID and never validated',
         $q$SELECT count(*) FROM pg_constraint
             WHERE connamespace = 'public'::regnamespace AND NOT convalidated$q$),
        ('FAIL', 'schema.indexes_valid',
         'invalid or not-ready indexes (an interrupted CREATE INDEX CONCURRENTLY)',
         $q$SELECT count(*) FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid
             WHERE c.relnamespace = 'public'::regnamespace AND NOT (i.indisvalid AND i.indisready)$q$),
        ('FAIL', 'schema.table_owner',
         'public tables not owned by stockwright_owner',
         $q$SELECT count(*) FROM pg_class
             WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p')
               AND pg_get_userbyid(relowner) <> 'stockwright_owner'$q$),
        ('FAIL', 'roles.runtime_unprivileged',
         'stockwright_api or stockwright_app is superuser, BYPASSRLS, or may create roles or databases',
         $q$SELECT count(*) FROM pg_roles
             WHERE rolname IN ('stockwright_api', 'stockwright_app')
               AND (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb)$q$),
        ('FAIL', 'roles.audit_append_only',
         'UPDATE, DELETE or TRUNCATE on audit_log granted to the application role',
         $q$SELECT count(*) FROM information_schema.role_table_grants
             WHERE table_schema = 'public' AND table_name = 'audit_log'
               AND grantee IN ('stockwright_app', 'stockwright_api')
               AND privilege_type IN ('UPDATE', 'DELETE', 'TRUNCATE')$q$),
        -- Data the constraints cannot express -----------------------------------------------------------
        ('FAIL', 'models.one_champion',
         'organisations with more than one champion model',
         $q$SELECT count(*) FROM (SELECT org_id FROM public.model_versions WHERE stage = 'champion'
                                   GROUP BY org_id HAVING count(*) > 1) x$q$),
        ('FAIL', 'models.backtest_reference',
         'model versions whose metrics.backtest_id names no backtest of the same organisation',
         $q$SELECT count(*) FROM public.model_versions m
             WHERE m.metrics ? 'backtest_id'
               AND NOT EXISTS (SELECT 1 FROM public.backtests b
                                WHERE b.org_id = m.org_id AND b.id::text = m.metrics->>'backtest_id')$q$),
        ('FAIL', 'backtests.candidate_reference',
         'succeeded backtests whose summary names a candidate model that does not exist',
         $q$SELECT count(*) FROM public.backtests b
             WHERE b.status = 'succeeded' AND b.summary ? 'candidate_model_version_id'
               AND NOT EXISTS (SELECT 1 FROM public.model_versions m WHERE m.org_id = b.org_id
                                  AND m.id::text = b.summary->>'candidate_model_version_id')$q$),
        ('FAIL', 'backtests.one_candidate',
         'backtests with more than one candidate model (a job written twice)',
         $q$SELECT count(*) FROM (SELECT org_id, metrics->>'backtest_id' FROM public.model_versions
                                   WHERE metrics ? 'backtest_id' GROUP BY 1, 2 HAVING count(*) > 1) x$q$),
        ('FAIL', 'backtests.unfinished_without_job',
         'queued or running backtests whose job is gone or succeeded (they would never finish)',
         $q$SELECT count(*) FROM public.backtests b LEFT JOIN public.jobs j ON j.id = b.job_id
             WHERE b.status IN ('queued', 'running') AND (j.id IS NULL OR j.status = 'succeeded')$q$),
        ('FAIL', 'jobs.running_unlocked',
         'running jobs without an owner or a heartbeat (the reaper cannot recover them)',
         $q$SELECT count(*) FROM public.jobs
             WHERE status = 'running' AND (locked_by IS NULL OR heartbeat_at IS NULL)$q$),
        ('FAIL', 'jobs.payload_reference',
         'queued or running product jobs whose payload names a missing upload or backtest',
         $q$SELECT count(*) FROM public.jobs j
             WHERE j.status IN ('queued', 'running') AND (
                   (j.kind = 'ingest_upload' AND NOT EXISTS (SELECT 1 FROM public.uploads u
                        WHERE u.org_id = j.org_id AND u.id::text = j.payload->>'upload_id'))
                OR (j.kind = 'backtest' AND NOT EXISTS (SELECT 1 FROM public.backtests b
                        WHERE b.org_id = j.org_id AND b.id::text = j.payload->>'backtest_id')))$q$),
        ('FAIL', 'orgs.owner',
         'live organisations without an owner',
         $q$SELECT count(*) FROM public.organizations o
             WHERE o.deleted_at IS NULL
               AND NOT EXISTS (SELECT 1 FROM public.memberships m
                                WHERE m.org_id = o.id AND m.role = 'owner')$q$),
        ('FAIL', 'users.deleted_sessions',
         'live sessions of deleted accounts',
         $q$SELECT count(*) FROM public.sessions s JOIN public.users u ON u.id = s.user_id
             WHERE u.deleted_at IS NOT NULL AND s.revoked_at IS NULL AND s.expires_at > now()$q$),
        ('WARN', 'jobs.stale_heartbeat',
         'running jobs with a heartbeat older than 10 minutes (no worker is reaping: is one running?)',
         $q$SELECT count(*) FROM public.jobs
             WHERE status = 'running' AND heartbeat_at < now() - interval '10 minutes'$q$),
        ('WARN', 'jobs.overdue',
         'queued jobs due for more than 30 minutes (workers down, or missing handlers for a kind)',
         $q$SELECT count(*) FROM public.jobs
             WHERE status = 'queued' AND run_after < now() - interval '30 minutes'$q$),
        ('WARN', 'uploads.stalled',
         'pending or processing uploads without a queued or running ingest job',
         $q$SELECT count(*) FROM public.uploads u
             WHERE u.status IN ('pending', 'processing')
               AND NOT EXISTS (SELECT 1 FROM public.jobs j
                                WHERE j.org_id = u.org_id AND j.kind = 'ingest_upload'
                                  AND j.status IN ('queued', 'running')
                                  AND j.payload->>'upload_id' = u.id::text)$q$),
        ('WARN', 'orgs.deletion_pending',
         'organisations whose deletion was requested more than a day ago and is not finished',
         $q$SELECT count(*) FROM public.organizations
             WHERE deleted_at IS NOT NULL AND deleted_at < now() - interval '1 day'$q$)
        ) AS c(severity, name, description, query)
    LOOP
        EXECUTE check_row.query INTO violations;
        IF violations = 0 THEN
            RAISE NOTICE 'ok   %', check_row.name;
        ELSIF check_row.severity = 'WARN' THEN
            warnings := warnings + 1;
            RAISE WARNING 'WARN % (% rows): %', check_row.name, violations, check_row.description;
        ELSE
            failures := failures + 1;
            RAISE WARNING 'FAIL % (% rows): %', check_row.name, violations, check_row.description;
        END IF;
    END LOOP;

    IF failures > 0 THEN
        RAISE EXCEPTION 'integrity check failed: % failing check(s), % warning(s)', failures, warnings
            USING ERRCODE = 'P0001';
    END IF;
    RAISE NOTICE 'integrity check passed: 0 failing checks, % warning(s)', warnings;
END
$integrity$;

COMMIT;

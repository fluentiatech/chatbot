-- ═══════════════════════════════════════════════════════════════
-- 005_query_logs_partition.sql — query_logs particionada por mes.
--
-- query_logs es la tabla que más rápido crece (una fila por consulta). La
-- convertimos en PARTICIONADA por RANGE(created_at): la retención pasa a ser
-- "soltar la partición del mes viejo" (instantáneo, sin DELETE masivo ni bloat).
-- Idempotente: si ya está particionada, no hace nada.
-- ═══════════════════════════════════════════════════════════════

DO $$
DECLARE
    cur_start date := date_trunc('month', now())::date;
BEGIN
    -- ¿Ya es particionada? Entonces nada que hacer.
    IF EXISTS (
        SELECT 1 FROM pg_partitioned_table pt
        JOIN pg_class c ON c.oid = pt.partrelid
        WHERE c.relname = 'query_logs'
    ) THEN
        RAISE NOTICE 'query_logs ya está particionada; se omite.';
        RETURN;
    END IF;

    ALTER TABLE query_logs RENAME TO query_logs_legacy;

    -- Libera los nombres de índices/PK para que los reutilice la tabla nueva.
    ALTER TABLE query_logs_legacy DROP CONSTRAINT IF EXISTS query_logs_pkey;
    DROP INDEX IF EXISTS idx_query_logs_tenant_time;
    DROP INDEX IF EXISTS idx_query_logs_conv;

    CREATE TABLE query_logs (
        id              UUID NOT NULL DEFAULT gen_random_uuid(),
        tenant_id       TEXT NOT NULL,
        user_id         TEXT,
        conversation_id UUID,
        query           TEXT NOT NULL,
        retrieved_ids   UUID[],
        top_score       REAL,
        model_used      TEXT,
        input_tokens    INT,
        output_tokens   INT,
        answered        BOOLEAN,
        latency_ms      INT,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (id, created_at)            -- la PK debe incluir la clave de partición
    ) PARTITION BY RANGE (created_at);

    CREATE INDEX idx_query_logs_tenant_time ON query_logs (tenant_id, created_at DESC);
    CREATE INDEX idx_query_logs_conv        ON query_logs (conversation_id);

    -- Partición por defecto: red de seguridad para que ninguna inserción falle.
    CREATE TABLE query_logs_default PARTITION OF query_logs DEFAULT;

    -- Mes anterior, actual y siguiente (los datos legacy son recientes).
    EXECUTE format('CREATE TABLE query_logs_%s PARTITION OF query_logs FOR VALUES FROM (%L) TO (%L)',
        to_char(cur_start - interval '1 month', 'YYYYMM'),
        (cur_start - interval '1 month')::date, cur_start);
    EXECUTE format('CREATE TABLE query_logs_%s PARTITION OF query_logs FOR VALUES FROM (%L) TO (%L)',
        to_char(cur_start, 'YYYYMM'), cur_start, (cur_start + interval '1 month')::date);
    EXECUTE format('CREATE TABLE query_logs_%s PARTITION OF query_logs FOR VALUES FROM (%L) TO (%L)',
        to_char(cur_start + interval '1 month', 'YYYYMM'),
        (cur_start + interval '1 month')::date, (cur_start + interval '2 month')::date);

    INSERT INTO query_logs
        (id, tenant_id, user_id, conversation_id, query, retrieved_ids, top_score,
         model_used, input_tokens, output_tokens, answered, latency_ms, created_at)
    SELECT
        id, tenant_id, user_id, conversation_id, query, retrieved_ids, top_score,
        model_used, input_tokens, output_tokens, answered, latency_ms, created_at
    FROM query_logs_legacy;
    DROP TABLE query_logs_legacy;
END $$;

-- ─────────────────────────────────────────────────────────────
-- Mantenimiento: crea particiones por adelantado y aplica retención.
-- Llamar periódicamente (ver scripts/maintenance.py).
-- ─────────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION maintain_query_logs(retention_days int DEFAULT 90)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    m       date;
    pname   text;
    part    record;
    cutoff  date := (now() - make_interval(days => retention_days))::date;
BEGIN
    -- Asegura las particiones de este mes y los dos siguientes (crear ANTES de
    -- que lleguen filas evita que caigan en la partición DEFAULT).
    FOR m IN
        SELECT generate_series(date_trunc('month', now()),
                               date_trunc('month', now()) + interval '2 month',
                               interval '1 month')::date
    LOOP
        pname := 'query_logs_' || to_char(m, 'YYYYMM');
        IF NOT EXISTS (SELECT 1 FROM pg_class WHERE relname = pname) THEN
            EXECUTE format('CREATE TABLE %I PARTITION OF query_logs FOR VALUES FROM (%L) TO (%L)',
                           pname, m, (m + interval '1 month')::date);
        END IF;
    END LOOP;

    -- Retención: suelta las particiones mensuales cuyo mes terminó antes del corte.
    FOR part IN
        SELECT relname FROM pg_class WHERE relname ~ '^query_logs_[0-9]{6}$'
    LOOP
        IF (to_date(right(part.relname, 6), 'YYYYMM') + interval '1 month')::date <= cutoff THEN
            EXECUTE format('DROP TABLE IF EXISTS %I', part.relname);
        END IF;
    END LOOP;
END $$;

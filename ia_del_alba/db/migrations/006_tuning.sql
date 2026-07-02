-- ═══════════════════════════════════════════════════════════════
-- 006_tuning.sql — Ajustes de recuperación a escala.
--
-- hnsw.ef_search controla cuántos candidatos explora el índice HNSW por
-- búsqueda: más alto = mejor recall (menos falsos "no sé" cuando el corpus
-- crece y los filtros podan el grafo), a cambio de algo más de latencia. El
-- valor por defecto de pgvector es 40; lo subimos a 100.
--
-- Se fija a nivel de BASE DE DATOS (no por conexión) para que sea seguro con
-- PgBouncer en modo transaction (nada de SET que se filtre entre clientes).
-- ═══════════════════════════════════════════════════════════════

DO $$
BEGIN
    EXECUTE format('ALTER DATABASE %I SET hnsw.ef_search = 100', current_database());
END $$;

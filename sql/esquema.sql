-- ============================================================================
-- Esquema de la práctica 9 · PostgreSQL + pgvector con aislamiento por tenant
--
-- Lo ejecuta el administrador (01_preparar_bd.py), después de crear el rol app_agente.
-- Se puede ejecutar varias veces: todo es idempotente.
-- ============================================================================

-- 1) pgvector: tipo VECTOR, operador <=> (distancia coseno) e índices vectoriales
CREATE EXTENSION IF NOT EXISTS vector;

-- 2) Tabla de frases. Cada fila pertenece a un tenant (cliente).
--    tenant_id se rellena SOLO desde la sesión: la aplicación no lo envía,
--    así no puede equivocarse de cliente al insertar.
CREATE TABLE IF NOT EXISTS frases (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id  TEXT NOT NULL DEFAULT current_setting('app.tenant_id'),
    texto      TEXT NOT NULL,
    embedding  VECTOR(384) NOT NULL           -- 384 = dimensiones de paraphrase-multilingual-MiniLM-L12-v2
);

-- 3) Índices
--    · B-tree por tenant: con pocos datos por cliente, Postgres filtra por tenant y ordena (exacto y rápido).
--    · HNSW por coseno: búsqueda aproximada rápida cuando un cliente tiene muchos miles de vectores.
CREATE INDEX IF NOT EXISTS frases_tenant_idx     ON frases (tenant_id);
CREATE INDEX IF NOT EXISTS frases_embedding_hnsw ON frases USING hnsw (embedding vector_cosine_ops);

-- 4) Row-Level Security: es la BASE DE DATOS quien filtra por tenant, aunque la consulta no lleve WHERE.
--    · USING      -> qué filas se pueden LEER o BORRAR: solo las del tenant de la sesión.
--    · WITH CHECK -> qué filas se pueden ESCRIBIR: solo con el tenant de la sesión.
--    Sin tenant en la sesión, current_setting(..., true) es NULL y no se ve ninguna fila.
--    FORCE aplica la política también al propietario de la tabla (el superusuario siempre se la salta;
--    por eso la aplicación NUNCA se conecta como postgres).
ALTER TABLE frases ENABLE ROW LEVEL SECURITY;
ALTER TABLE frases FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS aislamiento_tenant ON frases;
CREATE POLICY aislamiento_tenant ON frases
    USING      (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));

-- 5) Permisos mínimos para la aplicación: leer, insertar y borrar. Nada de UPDATE, ALTER ni DROP.
REVOKE ALL ON frases FROM PUBLIC;
GRANT SELECT, INSERT, DELETE ON frases TO app_agente;
GRANT USAGE ON SEQUENCE frases_id_seq TO app_agente;

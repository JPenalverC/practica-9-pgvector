"""Paso 1 · pgvector en Docker: extensión, tabla con columna vector(384), índices y Row-Level Security.

Antes:  docker compose up -d
Ejecutar: python 01_preparar_bd.py      (salida en salidas/01_preparar_bd.txt)
"""
import os

from psycopg import sql

from db import RAIZ, conectar_admin, esperar_bd, guardar_salida

guardar_salida("01_preparar_bd")
esperar_bd()
admin = conectar_admin(registrar_vector=False)
APP_USER = os.getenv("APP_USER", "app_agente")

# 1) Rol de la aplicación: puede conectarse, pero no es superusuario, no se salta RLS,
#    no puede crear bases de datos ni roles, y no es dueño de la tabla.
existe = admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_USER,)).fetchone()
orden = "ALTER" if existe else "CREATE"
admin.execute(sql.SQL(orden + " ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE").format(
    sql.Identifier(APP_USER), sql.Literal(os.environ["APP_PASSWORD"])))
admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
    sql.Identifier(os.getenv("PG_DB", "practica9")), sql.Identifier(APP_USER)))
# Con filtros por tenant, el recorrido iterativo del índice HNSW sigue buscando hasta reunir los k
# resultados del tenant (pgvector >= 0.8), en el orden exacto de distancia.
admin.execute(sql.SQL("ALTER ROLE {} SET hnsw.iterative_scan = 'strict_order'").format(sql.Identifier(APP_USER)))
# El mejor plan depende del tenant: con miles de vectores conviene el índice HNSW; con 5 frases, filtrar por
# tenant y ordenar. Si se reutiliza un plan genérico guardado (psycopg prepara las consultas repetidas),
# un tenant pequeño hereda el plan del grande y recorre el HNSW entero. Se planifica en cada consulta.
admin.execute(sql.SQL("ALTER ROLE {} SET plan_cache_mode = 'force_custom_plan'").format(sql.Identifier(APP_USER)))

# 2) Esquema: extensión, tabla, índices, RLS y permisos
admin.execute((RAIZ / "sql" / "esquema.sql").read_text(encoding="utf-8"))

# 3) Comprobaciones
version_pg = admin.execute("SHOW server_version").fetchone()[0]
version_vector = admin.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()[0]
print(f"PostgreSQL {version_pg} en Docker · extensión pgvector {version_vector}\n")

print("Tabla frases:")
for columna, tipo, nulo, defecto in admin.execute("""
        SELECT a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull, pg_get_expr(d.adbin, d.adrelid)
        FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
        WHERE a.attrelid = 'frases'::regclass AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum"""):
    print(f"   {columna:<10} {tipo:<12} {'NOT NULL' if nulo else '':<9} {('por defecto ' + defecto) if defecto else ''}")

print("\nÍndices:")
for nombre, definicion in admin.execute(
        "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'frases' ORDER BY indexname"):
    print(f"   {nombre:<22} {definicion.split(' USING ')[1]}")

rls, forzado, dueno = admin.execute("""SELECT relrowsecurity, relforcerowsecurity, pg_get_userbyid(relowner)
                                       FROM pg_class WHERE oid = 'frases'::regclass""").fetchone()
print(f"\nRow-Level Security activada: {rls} · forzada también para el propietario: {forzado} · propietario: {dueno}")
for nombre, usando, comprobando in admin.execute(
        "SELECT policyname, qual, with_check FROM pg_policies WHERE tablename = 'frases'"):
    print(f"   política {nombre}: USING {usando} · WITH CHECK {comprobando}")

print("\nRol de la aplicación:")
for rol, superu, bypass, crea_bd, crea_rol in admin.execute(
        "SELECT rolname, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = %s",
        (APP_USER,)):
    print(f"   {rol}: superusuario={superu} · se salta RLS={bypass} · crea BD={crea_bd} · crea roles={crea_rol}")
for (ajuste,) in admin.execute("""SELECT unnest(s.setconfig) FROM pg_db_role_setting s
                                   JOIN pg_roles r ON r.oid = s.setrole WHERE r.rolname = %s""", (APP_USER,)):
    print(f"   ajuste del rol: {ajuste}")
permisos = admin.execute("""SELECT string_agg(privilege_type, ', ' ORDER BY privilege_type)
                            FROM information_schema.role_table_grants
                            WHERE table_name = 'frases' AND grantee = %s""", (APP_USER,)).fetchone()[0]
print(f"   permisos sobre frases: {permisos}")

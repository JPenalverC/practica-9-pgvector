"""Requisito 3 · Rendimiento razonable de las consultas, con el filtro por tenant activo.

Con 10 frases cualquier consulta es instantánea y Postgres ni usa el índice vectorial. Para medir algo
con sentido, este script:
  1) Añade una carga SINTÉTICA de 5 tenants x 20.000 vectores (agrupados en temas, como los embeddings
     reales) y reconstruye el índice HNSW.
  2) Mide, con el rol de la aplicación y RLS activo, la latencia de la búsqueda de 2 vecinos:
       · en un tenant grande (20.000 vectores) -> Postgres usa el índice HNSW
       · en un tenant pequeño (acme, 5 frases) -> Postgres usa el índice por tenant y ordena
  3) Compara el HNSW con la búsqueda EXACTA (sin índice vectorial): velocidad y recall@2.
  4) Muestra los planes con EXPLAIN ANALYZE y el tamaño de tabla e índices.
  5) Borra la carga sintética (salvo con --mantener). Las 10 frases de la práctica no se tocan.

Ejecutar: python 05_rendimiento.py      (salida en salidas/05_rendimiento.txt)
"""
import argparse
import time

import numpy as np

from db import (CONSULTA_BUSQUEDA, DIMENSIONES, buscar, conectar_admin, conectar_app, embedding, guardar_salida,
                recortar_vectores, sesion_tenant)

p = argparse.ArgumentParser()
p.add_argument("--tenants", type=int, default=5)
p.add_argument("--por-tenant", type=int, default=20_000)
p.add_argument("--consultas", type=int, default=200)
p.add_argument("--mantener", action="store_true", help="no borrar la carga sintética al terminar")
a = p.parse_args()

guardar_salida("05_rendimiento")
rng = np.random.default_rng(42)
admin, app = conectar_admin(), conectar_app()
TENANTS = [f"carga_{i}" for i in range(1, a.tenants + 1)]
TEMAS_POR_TENANT = 200


INDICE_HNSW = "CREATE INDEX frases_embedding_hnsw ON frases USING hnsw (embedding vector_cosine_ops)"


def normalizar(m):
    return m / np.linalg.norm(m, axis=-1, keepdims=True)


def miles(n):
    return f"{n:,}".replace(",", ".")


# 1) Carga sintética: cada tenant tiene sus propios "temas" (centros) y sus vectores alrededor.
#    Se quita el índice HNSW durante la carga (insertar fila a fila en el índice es lento) y se
#    vuelve a crear después, con la misma definición que en sql/esquema.sql.
admin.execute("DELETE FROM frases WHERE tenant_id LIKE 'carga\\_%'")
centros = {t: normalizar(rng.normal(size=(TEMAS_POR_TENANT, DIMENSIONES))) for t in TENANTS}
admin.execute("DROP INDEX frases_embedding_hnsw")
t0 = time.perf_counter()
with admin.cursor() as cur, cur.copy("COPY frases (tenant_id, texto, embedding) FROM STDIN WITH (FORMAT BINARY)") as cp:
    cp.set_types(["text", "text", "vector"])
    for t in TENANTS:
        temas = rng.integers(0, TEMAS_POR_TENANT, a.por_tenant)
        vectores = normalizar(centros[t][temas] + rng.normal(scale=0.05, size=(a.por_tenant, DIMENSIONES)))
        for i, v in enumerate(vectores.astype(np.float32)):
            cp.write_row((t, f"{t} documento {i}", v))
carga_s = time.perf_counter() - t0

t0 = time.perf_counter()
admin.execute("SET maintenance_work_mem = '1GB'")
admin.execute(INDICE_HNSW)
indice_s = time.perf_counter() - t0
admin.execute("VACUUM ANALYZE frases")

total = admin.execute("SELECT count(*) FROM frases").fetchone()[0]
print(f"Carga: {miles(total)} filas en la tabla ({a.tenants} tenants sintéticos x {miles(a.por_tenant)} + las 10 frases)")
print(f"   inserción con COPY: {carga_s:.1f} s · construcción del índice HNSW: {indice_s:.1f} s")
for nombre, tamano in admin.execute("""
        SELECT c.relname, pg_size_pretty(pg_relation_size(c.oid))
        FROM pg_class c WHERE c.relname IN ('frases', 'frases_embedding_hnsw', 'frases_tenant_idx')
        ORDER BY c.relname"""):
    print(f"   tamaño de {nombre}: {tamano}")


# 2) y 3) Latencia y recall@2 con el rol de la aplicación (RLS activo)
def medir(tenant, consultas, exacta=False):
    """Devuelve (latencias en ms, ids devueltos) para una lista de vectores de consulta."""
    latencias, ids = [], []
    for q in consultas:
        t0 = time.perf_counter()
        with sesion_tenant(app, tenant):
            if exacta:   # sin índice vectorial: recorre todas las filas del tenant y ordena (resultado exacto)
                app.execute("SET LOCAL enable_indexscan = off")
            filas = app.execute("SELECT id FROM frases ORDER BY embedding <=> %(q)s LIMIT 2", {"q": q}).fetchall()
        latencias.append((time.perf_counter() - t0) * 1000)
        ids.append({i for (i,) in filas})
    return np.array(latencias), ids


def plan(tenant, q, exacta=False):
    with sesion_tenant(app, tenant):
        if exacta:
            app.execute("SET LOCAL enable_indexscan = off")
        return [recortar_vectores(l) for (l,) in app.execute(
            "EXPLAIN (ANALYZE, COSTS OFF, BUFFERS OFF) " + CONSULTA_BUSQUEDA, {"q": q, "k": 2})]


grande = TENANTS[0]
consultas = normalizar(centros[grande][rng.integers(0, TEMAS_POR_TENANT, a.consultas)]
                       + rng.normal(scale=0.05, size=(a.consultas, DIMENSIONES))).astype(np.float32)
medir(grande, consultas[:10])                                # calentamiento (caché de la base de datos)
lat_hnsw, ids_hnsw = medir(grande, consultas)
lat_exacta, ids_exacta = medir(grande, consultas, exacta=True)
recall = np.mean([len(h & e) / 2 for h, e in zip(ids_hnsw, ids_exacta)])

consultas_acme = [embedding("No me acuerdo de mi clave")] * a.consultas
lat_acme, _ = medir("acme", consultas_acme)


def resumen(lat):
    return f"mediana {np.median(lat):6.2f} ms · p95 {np.percentile(lat, 95):6.2f} ms"


print(f"\nLatencia de la búsqueda de 2 vecinos ({a.consultas} consultas, rol app_agente con RLS, "
      "medida desde Python e incluyendo la ida y vuelta a la base de datos):")
print(f"   tenant '{grande}' ({miles(a.por_tenant)} vectores), índice HNSW:     {resumen(lat_hnsw)}")
print(f"   tenant '{grande}' ({miles(a.por_tenant)} vectores), búsqueda exacta: {resumen(lat_exacta)}")
print(f"   tenant 'acme' (5 frases):                        {resumen(lat_acme)}")
print(f"   recall@2 del HNSW frente a la búsqueda exacta: {recall:.3f}")
print(f"   el HNSW es {np.median(lat_exacta) / np.median(lat_hnsw):.1f} veces más rápido que la búsqueda exacta")

t0 = time.perf_counter()
filas = buscar(app, "acme", "No me acuerdo de mi clave")
print(f"\nConsulta completa en 'acme' (texto -> embedding -> base de datos): {(time.perf_counter() - t0) * 1000:.1f} ms")
print(f"   1º: {filas[0][0]}")

# 4) Planes
for titulo, tenant, q, exacta in [
        (f"tenant '{grande}', plan elegido por Postgres", grande, consultas[0], False),
        (f"tenant '{grande}', búsqueda exacta (índice vectorial desactivado)", grande, consultas[0], True),
        ("tenant 'acme', plan elegido por Postgres", "acme", consultas_acme[0], False)]:
    print(f"\nEXPLAIN ANALYZE · {titulo}:")
    for linea in plan(tenant, q, exacta):
        print("   " + linea)

# 5) Limpieza
if not a.mantener:
    admin.execute("DELETE FROM frases WHERE tenant_id LIKE 'carga\\_%'")
    admin.execute("REINDEX INDEX frases_embedding_hnsw")   # el índice vuelve a contener solo las 10 frases
    admin.execute("VACUUM ANALYZE frases")
    print(f"\nCarga sintética borrada: quedan {admin.execute('SELECT count(*) FROM frases').fetchone()[0]} filas.")

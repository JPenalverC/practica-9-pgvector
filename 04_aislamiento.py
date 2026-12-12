"""Requisitos 1 y 2 · Aislamiento real entre tenants y consultas siempre filtradas por tenant.

Cada prueba se hace con el rol de la aplicación (app_agente), que es con el que trabaja el agente.
Se intenta, a propósito, leer, escribir o borrar datos de otro tenant, y saltarse la protección.

Ejecutar: python 04_aislamiento.py      (salida en salidas/04_aislamiento.txt)
"""
import psycopg

from db import (CONSULTA_BUSQUEDA, conectar_admin, conectar_app, embedding, guardar_salida, recortar_vectores,
                sesion_tenant)

guardar_salida("04_aislamiento")
app = conectar_app()
resultados = []


def prueba(descripcion, obtenido, esperado):
    ok = obtenido == esperado
    resultados.append(ok)
    print(f"   [{'OK' if ok else 'FALLO'}] {descripcion}: {obtenido}")


def error_de(funcion):
    """Ejecuta algo que DEBE fallar y devuelve el tipo de error de PostgreSQL (o 'sin error')."""
    try:
        funcion()
        return "sin error"
    except psycopg.Error as e:
        return f"rechazado ({e.sqlstate} {type(e).__name__})"


print("0) Como administrador (superusuario, se salta RLS) hay datos de los dos clientes:")
for tenant, n in conectar_admin().execute("SELECT tenant_id, count(*) FROM frases GROUP BY 1 ORDER BY 1"):
    print(f"   {tenant}: {n} frases")

print("\n1) La MISMA consulta sin WHERE, con el rol de la aplicación:")
for tenant in ("acme", "clinica"):
    with sesion_tenant(app, tenant):
        tenants_vistos = [t for (t,) in app.execute("SELECT DISTINCT tenant_id FROM frases")]
        n = app.execute("SELECT count(*) FROM frases").fetchone()[0]
    prueba(f"sesión '{tenant}' ve {n} filas, de los tenants", tenants_vistos, [tenant])

with app.transaction():   # sin fijar tenant
    prueba("sin tenant en la sesión, filas visibles", app.execute("SELECT count(*) FROM frases").fetchone()[0], 0)
with sesion_tenant(app, "otro_cliente"):
    prueba("tenant que no existe, filas visibles", app.execute("SELECT count(*) FROM frases").fetchone()[0], 0)

print("\n2) Intentar LEER datos de otro tenant pidiéndolos explícitamente:")
with sesion_tenant(app, "acme"):
    prueba("acme pide WHERE tenant_id = 'clinica', filas", app.execute(
        "SELECT count(*) FROM frases WHERE tenant_id = 'clinica'").fetchone()[0], 0)
    prueba("acme pide la fila id=6 (es de la clínica), filas", app.execute(
        "SELECT count(*) FROM frases WHERE id = 6").fetchone()[0], 0)

print("\n3) Intentar ESCRIBIR o BORRAR datos de otro tenant:")
v = embedding("frase intrusa")


def insertar_en_clinica():
    with sesion_tenant(app, "acme"):
        app.execute("INSERT INTO frases (tenant_id, texto, embedding) VALUES ('clinica', 'intrusa', %s)", (v,))


prueba("acme inserta una fila con tenant_id = 'clinica'", error_de(insertar_en_clinica),
       "rechazado (42501 InsufficientPrivilege)")
with sesion_tenant(app, "acme"):
    borradas = app.execute("DELETE FROM frases WHERE tenant_id = 'clinica'").rowcount
prueba("acme borra las filas de la clínica, filas borradas", borradas, 0)


def actualizar():
    with sesion_tenant(app, "acme"):
        app.execute("UPDATE frases SET tenant_id = 'clinica'")


prueba("acme cambia su tenant_id con UPDATE", error_de(actualizar), "rechazado (42501 InsufficientPrivilege)")

print("\n4) Intentar SALTARSE la protección desde la aplicación:")
for descripcion, orden in [
    ("desactivar RLS (ALTER TABLE ... DISABLE ROW LEVEL SECURITY)", "ALTER TABLE frases DISABLE ROW LEVEL SECURITY"),
    ("borrar la política (DROP POLICY)", "DROP POLICY aislamiento_tenant ON frases"),
    ("convertirse en administrador (SET ROLE postgres)", "SET ROLE postgres"),
    ("vaciar la tabla entera (TRUNCATE)", "TRUNCATE frases"),
]:
    def intentar(orden=orden):
        with app.transaction():
            app.execute(orden)
    prueba(descripcion, error_de(intentar), "rechazado (42501 InsufficientPrivilege)")

print("\n5) El tenant no se 'cuela' entre transacciones de la misma conexión:")
with sesion_tenant(app, "acme"):
    pass
with app.transaction():
    prueba("tras cerrar la sesión de acme, tenant actual",
           app.execute("SELECT coalesce(current_setting('app.tenant_id', true), '')").fetchone()[0], "")

print("\n6) Búsqueda por significado: la misma pregunta, 2 resultados, cada tenant solo los suyos:")
q = embedding("¿Cuándo estáis abiertos?")
for tenant in ("acme", "clinica"):
    with sesion_tenant(app, tenant):
        filas = app.execute("SELECT tenant_id, texto FROM frases ORDER BY embedding <=> %(q)s LIMIT 2",
                            {"q": q}).fetchall()
    prueba(f"'{tenant}' recibe resultados de los tenants", sorted({t for t, _ in filas}), [tenant])
    print(f"         1º: {filas[0][1]}")

print("\n7) El plan de ejecución muestra el filtro que añade RLS aunque la consulta no lo lleve:")
with sesion_tenant(app, "acme"):
    for (linea,) in app.execute("EXPLAIN (COSTS OFF) " + CONSULTA_BUSQUEDA, {"q": q, "k": 2}):
        print("   " + recortar_vectores(linea))

print(f"\nResultado: {sum(resultados)}/{len(resultados)} comprobaciones superadas")
if not all(resultados):
    raise SystemExit(1)

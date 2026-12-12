"""Pasos 2 y 3 · Generar los embeddings de las frases y guardarlas.

Se guardan con el rol de la aplicación y dentro de la sesión de cada tenant: tenant_id no se envía,
lo pone la base de datos a partir de la sesión. Se puede ejecutar varias veces (borra y vuelve a guardar
las frases de cada tenant).

Ejecutar: python 02_guardar_frases.py      (salida en salidas/02_guardar_frases.txt)
"""
import numpy as np

from db import DIMENSIONES, MODELO, conectar_app, embedding, guardar_salida, sesion_tenant
from frases import FRASES

guardar_salida("02_guardar_frases")
app = conectar_app()
print(f"Modelo de embeddings: {MODELO} ({DIMENSIONES} dimensiones, local y gratuito)\n")

for tenant, textos in FRASES.items():
    vectores = embedding(textos)
    with sesion_tenant(app, tenant):
        app.execute("DELETE FROM frases")                     # RLS: solo borra las de ESTE tenant
        with app.cursor() as cur:
            cur.executemany("INSERT INTO frases (texto, embedding) VALUES (%s, %s)", list(zip(textos, vectores)))

    print(f"Tenant '{tenant}': {len(textos)} frases guardadas")
    with sesion_tenant(app, tenant):
        for id_, tenant_bd, texto, v in app.execute("SELECT id, tenant_id, texto, embedding FROM frases ORDER BY id"):
            v = np.asarray(v.to_list() if hasattr(v, "to_list") else v)
            inicio = ", ".join(f"{x:+.3f}" for x in v[:4])
            print(f"   [{id_:>2}] {tenant_bd:<7} | [{inicio}, ...] ({len(v)} números, norma {np.linalg.norm(v):.2f}) | {texto}")
    print()

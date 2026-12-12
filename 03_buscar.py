"""Paso 4 · Dada una consulta, devolver las 2 frases más parecidas (del tenant que pregunta).

Ejecutar:
  python 03_buscar.py                                   -> consultas de ejemplo (salida en salidas/03_buscar.txt)
  python 03_buscar.py --tenant acme "¿cómo entro en la VPN?"   -> una consulta propia

La consulta SQL no lleva WHERE tenant_id: Row-Level Security filtra por el tenant de la sesión.
similitud = 1 - distancia coseno (1 = mismo significado, 0 = nada que ver).
"""
import argparse

from db import CONSULTA_BUSQUEDA, buscar, conectar_app, guardar_salida
from frases import CONSULTAS

p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
p.add_argument("consulta", nargs="?", help="texto a buscar")
p.add_argument("--tenant", default="acme", help="cliente que pregunta (acme o clinica)")
p.add_argument("-k", type=int, default=2, help="número de frases a devolver (por defecto 2)")
a = p.parse_args()

if a.consulta is None:
    guardar_salida("03_buscar")
    casos = CONSULTAS
    print("SQL de la búsqueda (igual para todos los tenants):" + CONSULTA_BUSQUEDA)
else:
    casos = [(a.tenant, a.consulta)]

app = conectar_app()
for tenant, consulta in casos:
    print(f"[{tenant}] Consulta: {consulta}")
    for posicion, (texto, distancia) in enumerate(buscar(app, tenant, consulta, a.k), 1):
        print(f"   {posicion}. similitud {1 - distancia:.3f} | {texto}")
    print()

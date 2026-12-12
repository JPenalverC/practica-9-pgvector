"""Conexiones, sesión por tenant, embeddings y búsqueda: lo comparten todos los scripts.

Dos conexiones distintas, a propósito:
  · conectar_admin() -> superusuario postgres. Solo crea el esquema (y la carga de rendimiento).
  · conectar_app()   -> rol app_agente, SIN privilegios y sujeto a Row-Level Security.
                        Es la que usa la aplicación para guardar y buscar.
"""
import os
import re
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from pgvector.psycopg import register_vector

RAIZ = Path(__file__).resolve().parent
load_dotenv(RAIZ / ".env")
sys.stdout.reconfigure(encoding="utf-8")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")   # sin barras de progreso al cargar el modelo
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")

# Modelo local y gratuito (sentence-transformers). Multilingüe: entiende las frases en español.
MODELO = "paraphrase-multilingual-MiniLM-L12-v2"
DIMENSIONES = 384

_TENANT_VALIDO = re.compile(r"^[a-z0-9_]{1,40}$")


def _conectar(usuario: str, clave: str, autocommit: bool = True) -> psycopg.Connection:
    return psycopg.connect(host=os.getenv("PG_HOST", "localhost"), port=int(os.getenv("PG_PORT", "5433")),
                           dbname=os.getenv("PG_DB", "practica9"), user=usuario, password=clave,
                           autocommit=autocommit, connect_timeout=5)


def conectar_admin(registrar_vector: bool = True) -> psycopg.Connection:
    """Superusuario: se salta RLS. Nunca se usa para las consultas de la aplicación."""
    conn = _conectar("postgres", os.environ["POSTGRES_PASSWORD"])
    if registrar_vector:
        register_vector(conn)
    return conn


def conectar_app() -> psycopg.Connection:
    """Rol de la aplicación. autocommit=True: cada sesion_tenant() es una transacción explícita."""
    conn = _conectar(os.getenv("APP_USER", "app_agente"), os.environ["APP_PASSWORD"])
    register_vector(conn)
    return conn


def esperar_bd(segundos: int = 60) -> None:
    """Espera a que el contenedor acepte conexiones (tras docker compose up)."""
    limite = time.monotonic() + segundos
    while True:
        try:
            conectar_admin(registrar_vector=False).close()
            return
        except psycopg.OperationalError:
            if time.monotonic() > limite:
                raise SystemExit("No se puede conectar a PostgreSQL. ¿Has ejecutado 'docker compose up -d'?")
            time.sleep(1)


@contextmanager
def sesion_tenant(conn: psycopg.Connection, tenant: str):
    """Abre una transacción en la que la sesión 'es' ese tenant.

    set_config(..., true) equivale a SET LOCAL: el tenant solo vale dentro de esta transacción y
    desaparece al terminar, así no se cuela en la siguiente consulta que haga la misma conexión.
    """
    if not _TENANT_VALIDO.match(tenant or ""):
        raise ValueError(f"Tenant no válido: {tenant!r}")
    with conn.transaction():
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
        yield conn


_modelo = None


def embedding(textos):
    """Texto(s) -> vector(es) normalizados de 384 números. El modelo se descarga la primera vez (~470 MB)."""
    global _modelo
    if _modelo is None:
        from sentence_transformers import SentenceTransformer
        _modelo = SentenceTransformer(MODELO, device="cpu")
    return _modelo.encode(textos, normalize_embeddings=True)


# Búsqueda por significado. No lleva WHERE tenant_id: el filtro lo añade Row-Level Security.
CONSULTA_BUSQUEDA = """
    SELECT texto, embedding <=> %(q)s AS distancia
    FROM frases
    ORDER BY embedding <=> %(q)s
    LIMIT %(k)s
"""


def buscar(conn: psycopg.Connection, tenant: str, consulta: str, k: int = 2):
    """Las k frases del tenant más parecidas a la consulta: [(texto, distancia_coseno), ...]."""
    q = embedding(consulta)
    with sesion_tenant(conn, tenant):
        return conn.execute(CONSULTA_BUSQUEDA, {"q": q, "k": k}).fetchall()


def recortar_vectores(linea: str) -> str:
    """En los planes de EXPLAIN, sustituye el vector de 384 números por un resumen legible."""
    return re.sub(r"'\[[^\]]*\]'::vector", "'[... 384 números ...]'::vector", linea)


class _Duplicar:
    """Escribe a la vez en la consola y en un archivo (para guardar la salida de cada script)."""

    def __init__(self, *destinos):
        self.destinos = destinos

    def write(self, texto):
        for d in self.destinos:
            d.write(texto)

    def flush(self):
        for d in self.destinos:
            d.flush()


def guardar_salida(nombre: str) -> None:
    """Todo lo que imprima el script se guarda también en salidas/<nombre>.txt."""
    carpeta = RAIZ / "salidas"
    carpeta.mkdir(exist_ok=True)
    archivo = open(carpeta / f"{nombre}.txt", "w", encoding="utf-8", newline="\n")
    sys.stdout = _Duplicar(sys.__stdout__, archivo)

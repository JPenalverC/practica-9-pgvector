"""Pruebas de la práctica 9.

  python -m unittest discover -s tests -v

Las de la clase SinBaseDeDatos no necesitan nada. Las de ConBaseDeDatos necesitan el contenedor
(docker compose up -d) y los pasos 01 y 02 ejecutados; si la base de datos no responde, se saltan.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg  # noqa: E402

from db import RAIZ, buscar, conectar_admin, conectar_app, embedding, sesion_tenant  # noqa: E402
from frases import CONSULTAS, FRASES  # noqa: E402


class SinBaseDeDatos(unittest.TestCase):
    def test_cinco_frases_por_tenant(self):
        self.assertEqual(set(FRASES), {"acme", "clinica"})
        for tenant, textos in FRASES.items():
            self.assertEqual(len(textos), 5, tenant)
            self.assertEqual(len(set(textos)), 5, tenant)

    def test_consultas_de_tenants_conocidos(self):
        self.assertTrue(all(t in FRASES for t, _ in CONSULTAS))

    def test_tenant_no_valido_se_rechaza_antes_de_tocar_la_bd(self):
        for malo in ["", "ACME", "acme'; DROP TABLE frases; --", "a" * 41, None]:
            with self.assertRaises(ValueError):
                with sesion_tenant(None, malo):
                    pass

    def test_esquema_con_rls_forzado_y_with_check(self):
        esquema = (RAIZ / "sql" / "esquema.sql").read_text(encoding="utf-8")
        for fragmento in ["ENABLE ROW LEVEL SECURITY", "FORCE ROW LEVEL SECURITY", "WITH CHECK",
                          "USING hnsw (embedding vector_cosine_ops)", "REVOKE ALL ON frases FROM PUBLIC"]:
            self.assertIn(fragmento, esquema)
        self.assertNotIn("UPDATE", esquema.split("GRANT")[-1])


def _bd_disponible():
    try:
        conectar_app().close()
        return True
    except Exception:
        return False


@unittest.skipUnless(_bd_disponible(), "PostgreSQL no disponible (docker compose up -d y pasos 01-02)")
class ConBaseDeDatos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = conectar_app()

    @classmethod
    def tearDownClass(cls):
        cls.app.close()

    def contar(self, tenant=None, where=""):
        if tenant is None:
            with self.app.transaction():
                return self.app.execute("SELECT count(*) FROM frases " + where).fetchone()[0]
        with sesion_tenant(self.app, tenant):
            return self.app.execute("SELECT count(*) FROM frases " + where).fetchone()[0]

    def test_rol_de_la_aplicacion_sin_privilegios(self):
        fila = conectar_admin().execute("""
            SELECT r.rolsuper, r.rolbypassrls, c.relowner = r.oid, c.relrowsecurity, c.relforcerowsecurity
            FROM pg_roles r, pg_class c
            WHERE r.rolname = 'app_agente' AND c.oid = 'frases'::regclass""").fetchone()
        self.assertEqual(fila, (False, False, False, True, True))

    def test_ajustes_del_rol_activos_en_la_sesion(self):
        with self.app.transaction():
            self.assertEqual(self.app.execute("SHOW plan_cache_mode").fetchone()[0], "force_custom_plan")
            self.assertEqual(self.app.execute("SHOW hnsw.iterative_scan").fetchone()[0], "strict_order")

    def test_cada_tenant_ve_solo_lo_suyo(self):
        for tenant in FRASES:
            with sesion_tenant(self.app, tenant):
                vistos = {t for (t,) in self.app.execute("SELECT tenant_id FROM frases")}
            self.assertEqual(vistos, {tenant})
            self.assertEqual(self.contar(tenant), 5)

    def test_sin_tenant_no_se_ve_nada(self):
        self.assertEqual(self.contar(), 0)
        self.assertEqual(self.contar("tenant_inexistente"), 0)

    def test_pedir_otro_tenant_explicitamente_devuelve_cero(self):
        self.assertEqual(self.contar("acme", "WHERE tenant_id = 'clinica'"), 0)

    def test_no_se_puede_escribir_en_otro_tenant(self):
        v = embedding("intrusa")
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with sesion_tenant(self.app, "acme"):
                self.app.execute("INSERT INTO frases (tenant_id, texto, embedding) VALUES ('clinica', 'x', %s)", (v,))
        with sesion_tenant(self.app, "acme"):
            self.assertEqual(self.app.execute("DELETE FROM frases WHERE tenant_id = 'clinica'").rowcount, 0)
        self.assertEqual(self.contar("clinica"), 5)

    def test_no_se_puede_desactivar_rls(self):
        for orden in ["ALTER TABLE frases DISABLE ROW LEVEL SECURITY", "SET ROLE postgres", "TRUNCATE frases"]:
            with self.subTest(orden=orden), self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with self.app.transaction():
                    self.app.execute(orden)

    def test_el_tenant_no_se_cuela_en_la_siguiente_transaccion(self):
        with sesion_tenant(self.app, "acme"):
            pass
        self.assertEqual(self.contar(), 0)

    def test_busqueda_devuelve_dos_del_propio_tenant(self):
        for tenant, consulta in CONSULTAS:
            filas = buscar(self.app, tenant, consulta)
            self.assertEqual(len(filas), 2)
            self.assertTrue(all(texto in FRASES[tenant] for texto, _ in filas))
            self.assertLessEqual(filas[0][1], filas[1][1])          # ordenadas por distancia

    def test_busqueda_por_significado(self):
        texto, _ = buscar(self.app, "acme", "No me acuerdo de mi clave")[0]
        self.assertIn("contraseña", texto)
        textos = {t for t, _ in buscar(self.app, "clinica", "¿Cuándo estáis abiertos?")}
        self.assertIn("La clínica abre de lunes a sábado de 10 a 20 horas.", textos)


if __name__ == "__main__":
    unittest.main()

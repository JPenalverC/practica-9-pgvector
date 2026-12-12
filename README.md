# Práctica 9 — Búsqueda por significado con PostgreSQL + pgvector

PostgreSQL con la extensión **pgvector** en **Docker**. Se guardan frases cortas con su *embedding*
(generado en local y gratis con **sentence-transformers**) y, dada una consulta, se devuelven las
**2 frases más parecidas**. La base de datos la comparten dos clientes (*tenants*) y está aislada con
**Row-Level Security**: cada cliente solo puede ver y tocar sus propias frases.

| Paso del enunciado | Dónde |
|---|---|
| 1) pgvector en Docker | [docker-compose.yml](docker-compose.yml) · [01_preparar_bd.py](01_preparar_bd.py) · [sql/esquema.sql](sql/esquema.sql) |
| 2) Generar embeddings de 5 frases | [02_guardar_frases.py](02_guardar_frases.py) · [frases.py](frases.py) (5 frases por tenant) |
| 3) Guardarlas | [02_guardar_frases.py](02_guardar_frases.py) |
| 4) Consultar y recuperar las 2 más cercanas | [03_buscar.py](03_buscar.py) |
| **Entregable**: script + salida | scripts de arriba + [salidas/](salidas/) |

| Requisito | Dónde se demuestra |
|---|---|
| Aislamiento real entre tenants | [04_aislamiento.py](04_aislamiento.py) → [salidas/04_aislamiento.txt](salidas/04_aislamiento.txt) (16/16) |
| Todas las consultas filtradas por tenant | Row-Level Security en [sql/esquema.sql](sql/esquema.sql) + plan de ejecución en la misma salida |
| Rendimiento razonable | [05_rendimiento.py](05_rendimiento.py) → [salidas/05_rendimiento.txt](salidas/05_rendimiento.txt) |

---

## 1. Resultado: la consulta y las 2 frases más similares

Salida de `python 03_buscar.py` ([salidas/03_buscar.txt](salidas/03_buscar.txt)).
`similitud = 1 − distancia coseno` (1 = mismo significado).

```
[acme] Consulta: No me acuerdo de mi clave
   1. similitud 0.570 | Para restablecer la contraseña entra en el portal y pulsa «He olvidado mi contraseña».
   2. similitud 0.187 | Los portátiles nuevos se solicitan con un ticket al departamento de compras.

[acme] Consulta: ¿Cuándo estáis abiertos?
   1. similitud 0.354 | El servicio técnico atiende de lunes a viernes de 8 a 18 horas.
   2. similitud 0.177 | Los portátiles nuevos se solicitan con un ticket al departamento de compras.

[clinica] Consulta: ¿Cuándo estáis abiertos?
   1. similitud 0.427 | La clínica abre de lunes a sábado de 10 a 20 horas.
   2. similitud 0.332 | Las citas se pueden cancelar hasta 24 horas antes sin coste.

[clinica] Consulta: ¿Qué horario tenéis?
   1. similitud 0.428 | Las citas se pueden cancelar hasta 24 horas antes sin coste.
   2. similitud 0.416 | La clínica abre de lunes a sábado de 10 a 20 horas.

[clinica] Consulta: Me duele muchísimo una muela y es domingo
   1. similitud 0.266 | La clínica abre de lunes a sábado de 10 a 20 horas.
   2. similitud 0.226 | Para urgencias dentales fuera de horario llama al teléfono de guardia.
```

- **Busca por significado, no por palabras:** "No me acuerdo de mi clave" encuentra la frase de la
  contraseña sin compartir ninguna palabra con ella.
- **La misma pregunta da respuestas distintas según el cliente:** "¿Cuándo estáis abiertos?" devuelve
  el horario del soporte de ACME o el de la clínica, porque cada uno solo ve sus frases.
- **Por qué 2 y no 1:** con "¿Qué horario tenéis?" la frase del horario de la clínica sale segunda, muy
  cerca de la primera (0,416 frente a 0,428). Pedir varias deja margen a estos casos.
- La base de datos siempre devuelve "las más parecidas", aunque se parezcan poco (la segunda de ACME tiene
  0,18). En un sistema real convendría un umbral mínimo de similitud.

También se puede lanzar una consulta propia:

```powershell
python 03_buscar.py --tenant acme "¿cómo entro en la VPN desde casa?"
```

---

## 2. Cómo está montado

### Base de datos en Docker

- Imagen fija `pgvector/pgvector:0.8.6-pg18`: **PostgreSQL 18.6 + pgvector 0.8.6**.
- Publicada solo en `127.0.0.1:5433` (el 5432 suele estar ocupado por un PostgreSQL local).
- Contraseñas en `.env` (no se sube al repositorio); plantilla en [.env.example](.env.example).
- Datos en un volumen de Docker: sobreviven a `docker compose down`.

### Tabla

```sql
CREATE TABLE frases (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id  TEXT NOT NULL DEFAULT current_setting('app.tenant_id'),
    texto      TEXT NOT NULL,
    embedding  VECTOR(384) NOT NULL
);
```

- **Embeddings**: `paraphrase-multilingual-MiniLM-L12-v2` (384 dimensiones, multilingüe, local y gratuito),
  normalizados. Es el modelo de la sesión: `all-MiniLM-L6-v2` está entrenado en inglés y falla en español.
- **Búsqueda**: `ORDER BY embedding <=> consulta LIMIT 2`, donde `<=>` es la distancia coseno de pgvector.
- `tenant_id` lo pone la base de datos a partir de la sesión: la aplicación nunca lo envía.

### Aislamiento entre tenants: Row-Level Security

El filtro por cliente no depende de que el código se acuerde de poner `WHERE tenant_id = ...`: lo aplica
**PostgreSQL en todas las consultas**.

1. **Dos roles.** `postgres` (superusuario) solo crea el esquema. La aplicación se conecta como
   **`app_agente`**: no es superusuario, no puede saltarse RLS (`NOBYPASSRLS`), no es dueña de la tabla y
   solo tiene `SELECT`, `INSERT` y `DELETE` (ni `UPDATE`, ni `ALTER`, ni `TRUNCATE`).
2. **Política** `aislamiento_tenant`:
   - `USING (tenant_id = current_setting('app.tenant_id', true))`: solo se leen y borran filas del tenant.
   - `WITH CHECK (...)`: solo se escriben filas del tenant.
   - `FORCE ROW LEVEL SECURITY`: la política se aplica también al dueño de la tabla.
3. **Sesión por tenant** ([db.py](db.py), `sesion_tenant`). Cada operación va en una transacción que fija
   el tenant con `set_config('app.tenant_id', tenant, true)`, el equivalente a `SET LOCAL`: al terminar la
   transacción el tenant desaparece y no se cuela en la siguiente consulta de la misma conexión. Sin
   tenant, la política compara con `NULL` y **no se ve ninguna fila**. Los nombres de tenant se validan
   (`^[a-z0-9_]{1,40}$`) y se pasan siempre como parámetro.

### Pruebas de aislamiento

Todas con el rol de la aplicación ([salidas/04_aislamiento.txt](salidas/04_aislamiento.txt)):

| Intento | Resultado |
|---|---|
| La misma consulta **sin WHERE** como `acme` y como `clinica` | 5 filas cada uno, solo las suyas |
| Consultar sin tenant, o con un tenant que no existe | 0 filas |
| `acme` pide `WHERE tenant_id = 'clinica'` o la fila `id = 6` de la clínica | 0 filas |
| `acme` inserta una fila con `tenant_id = 'clinica'` | rechazado (42501, viola la política) |
| `acme` borra las filas de la clínica | 0 filas borradas |
| `acme` cambia su `tenant_id` con `UPDATE` | rechazado (sin permiso) |
| Desactivar RLS, borrar la política, `SET ROLE postgres`, `TRUNCATE` | rechazado (42501) |
| Tenant después de cerrar la transacción | vacío |
| Búsqueda semántica de 2 resultados para cada tenant | solo frases del propio tenant |

El plan de ejecución muestra el filtro que añade RLS aunque la consulta no lo lleve:

```
Limit
  ->  Sort
        Sort Key: ((embedding <=> '[... 384 números ...]'::vector))
        ->  Seq Scan on frases
              Filter: (tenant_id = current_setting('app.tenant_id'::text, true))
```

---

## 3. Rendimiento

Con 10 frases cualquier consulta es instantánea y PostgreSQL ni siquiera usa el índice vectorial. Para
medir algo con sentido, [05_rendimiento.py](05_rendimiento.py) añade temporalmente **5 tenants sintéticos
de 20.000 vectores** (100.010 filas en total), mide con el rol de la aplicación y RLS activo, y al terminar
borra la carga.

**Índices:**
- `hnsw (embedding vector_cosine_ops)`: búsqueda aproximada rápida en tenants con muchos vectores.
- `btree (tenant_id)`: en tenants pequeños, filtra por tenant y ordena (exacto e inmediato).

**Ajustes del rol `app_agente`:**
- `hnsw.iterative_scan = strict_order` (pgvector ≥ 0.8): con el filtro por tenant, el índice HNSW sigue
  buscando hasta reunir los 2 resultados del tenant, en orden exacto de distancia.
- `plan_cache_mode = force_custom_plan`: ver el hallazgo más abajo.

| Medida (200 consultas, latencia medida desde Python, con la ida y vuelta) | Mediana | p95 |
|---|---:|---:|
| Tenant con 20.000 vectores, **índice HNSW** | **1,90 ms** | 2,91 ms |
| Tenant con 20.000 vectores, búsqueda exacta (sin índice vectorial) | 9,47 ms | 11,04 ms |
| Tenant `acme` (5 frases) | 1,71 ms | 2,22 ms |
| Consulta completa en `acme`: texto → embedding → base de datos | 12,4 ms (una consulta) | |

- **Recall@2 del HNSW frente a la búsqueda exacta: 0,990.** De los 400 resultados (200 consultas × 2),
  4 no coinciden con los de la búsqueda exacta.
- El HNSW es **5 veces más rápido** que recorrer las 20.000 filas del tenant, y la diferencia crece con
  el volumen.
- Carga de 100.000 vectores con `COPY`: 1,4 s. Construcción del índice HNSW: 9,0 s.
- Tamaño con 100.010 filas: tabla 157 MB, índice HNSW 195 MB, índice por tenant 0,7 MB.
- En la consulta completa, la mayor parte del tiempo es generar el embedding, no la base de datos.

PostgreSQL elige el plan según el tenant (`EXPLAIN ANALYZE` completo en la salida):

| Tenant | Plan | Tiempo en la base de datos |
|---|---|---:|
| 20.000 vectores | `Index Scan using frases_embedding_hnsw` + filtro RLS | 0,9 ms |
| 20.000 vectores, índice desactivado | `Bitmap Index Scan on frases_tenant_idx` + ordenar 20.000 filas | 9,8 ms |
| `acme`, 5 frases | `Index Scan using frases_tenant_idx` + ordenar 5 filas | 0,04 ms |

### Hallazgo: el plan guardado penaliza a los tenants pequeños

En la primera medición, `acme` tardaba **86 ms** en vez de unos 2 ms. La causa:

1. psycopg prepara en el servidor las consultas que se repiten.
2. PostgreSQL acaba usando un **plan genérico** guardado.
3. Ese plan se calculó con el tenant grande (usar el índice HNSW) y se reutilizaba para `acme`: recorría el
   HNSW de 100.000 vectores buscando sus 5 frases.

Por el mismo motivo, la "búsqueda exacta" parecía igual de rápida que el HNSW: también reutilizaba ese plan.

**Solución:** `ALTER ROLE app_agente SET plan_cache_mode = 'force_custom_plan'`. Cada consulta se
planifica con el tenant de la sesión, al coste de 0,04-0,11 ms de planificación por consulta. Las cifras de la tabla son
con este ajuste.

---

## 4. Cómo ejecutarlo

Requisitos: Docker Desktop y Python 3.12.

```powershell
# 1. Contraseñas: copiar la plantilla y cambiar las dos contraseñas
copy .env.example .env

# 2. Base de datos
docker compose up -d --wait

# 3. Entorno de Python
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.lock        # versiones exactas (requirements.in: dependencias directas)

# 4. Pasos (cada uno guarda su salida en salidas/)
python 01_preparar_bd.py      # extensión, tabla, índices, RLS y rol de la aplicación
python 02_guardar_frases.py   # embeddings de 5 frases por tenant y guardado (descarga el modelo la 1.ª vez, ~470 MB)
python 03_buscar.py           # consultas -> 2 frases más parecidas
python 04_aislamiento.py      # 16 comprobaciones de aislamiento
python 05_rendimiento.py      # carga sintética, latencias, recall y planes (~30 s)

# 5. Pruebas (14: 4 sin base de datos y 10 contra el contenedor)
python -m unittest discover -s tests -v

# Parar la base de datos (conserva los datos) o borrarla del todo
docker compose down
docker compose down -v
```

Entorno de las mediciones: Windows 11, Docker Desktop 29.10 (WSL2, 24 CPU y 16 GB visibles para Docker),
embeddings en CPU.

## 5. Estructura

```
docker-compose.yml     PostgreSQL 18 + pgvector 0.8.6 (puerto 5433, contraseñas desde .env)
sql/esquema.sql        extensión, tabla, índices, Row-Level Security y permisos (comentado)
db.py                  conexiones (admin / aplicación), sesión por tenant, embeddings y búsqueda
frases.py              5 frases por tenant y las consultas de ejemplo
01_preparar_bd.py      crea el rol de la aplicación y aplica el esquema
02_guardar_frases.py   genera los embeddings y guarda las frases
03_buscar.py           consulta -> 2 frases más parecidas
04_aislamiento.py      pruebas de aislamiento entre tenants
05_rendimiento.py      carga sintética, latencia, recall@2 y EXPLAIN ANALYZE
salidas/               salida de cada script
tests/                 pruebas automáticas
```

## 6. Limitaciones

- **El tenant lo fija la aplicación.** RLS impide que el código, por error o por una consulta mal escrita,
  lea o escriba datos de otro cliente. Pero una aplicación comprometida podría fijar otro tenant. En
  producción el tenant saldría de la autenticación del usuario (por ejemplo, un token firmado), nunca de un
  dato que envíe el propio usuario.
- **Los datos de rendimiento son sintéticos:** vectores aleatorios agrupados en temas, no embeddings de
  textos reales. Sirven para medir latencia y comportamiento del índice; el recall con datos reales puede
  ser distinto.
- **Volumen y entorno:** 100.000 vectores en un portátil, con un solo usuario a la vez. No se ha medido la
  concurrencia.
- **Muy pocas frases:** con 5 frases por cliente, la calidad de la búsqueda depende mucho de cómo esté
  escrita cada una. No se ha medido con un conjunto de preguntas etiquetadas.

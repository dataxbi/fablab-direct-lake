# Especificaciones del Proyecto: Benchmark TPC-DS — Direct Lake on OneLake

**Versión**: 1.0  
**Autor**: Nelson López  
**Fecha**: 2026-05-11  
**Estado**: Inicial

---

## 1. Objetivo

Medir el rendimiento del modo **Direct Lake** de los modelos semánticos de Microsoft Fabric ejecutando queries DAX equivalentes a las queries SQL del benchmark [fablab-sql-endpoint](https://github.com/dataxbi/fablab-sql-endpoint), sobre los mismos datos TPC-DS en las mismas condiciones de escala, caché y configuración de tablas.

El resultado del proyecto será un conjunto de métricas objetivas (latencias, fiabilidad) que permitirán comparar el rendimiento de los cinco escenarios benchmarcados de Direct Lake entre sí, y estimar el impacto de:
- La configuración de las tablas Delta en el Lakehouse (sin optimización, particionado, V-Order)
- El tipo de fuente (Lakehouse vs Warehouse)
- La fragmentación de ficheros Parquet

---

## 2. Relación con fablab-sql-endpoint

Este proyecto es el **complemento de Direct Lake** del benchmark `fablab-sql-endpoint`. Comparte:
- El mismo dataset TPC-DS SF100 ya ingestado en OneLake
- Los mismos seis escenarios físicos (mismos schemas en Lakehouse y Warehouse), de los cuales **cinco se benchmarcan**
- Una lógica similar de ejecución.
- La misma estructura de resultados (CSV + JSON)

Las diferencias clave son el **motor de consulta** y el **protocolo de ejecución**:

| Aspecto | fablab-sql-endpoint | fablab-direct-lake |
|---|---|---|
| Motor | SQL (pyodbc → ODBC) | DAX (Power BI REST API `executeQueries`) |
| Punto de conexión | SQL endpoint (LH / WH) | Modelo semántico Direct Lake |
| Queries | 5 archivos `.sql` | 5 archivos `.dax` (`EVALUATE ...`) |
| Aprovisionamiento adicional | Solo LH + WH (ya existentes) | 6 modelos semánticos Direct Lake |
| Protocolo de caché | Pausa/reanuda capacidad → cold → warm | **Cold medido (1 pasada) → warm medido (3 reps), capacidad siempre activa** |
| Gestión de capacidad | Pausa/reanuda via Azure ARM API | **No aplica — capacidad permanece activa** |

---

## 3. Alcance

### Dentro del alcance
- Creación de modelos semánticos Direct Lake (uno por escenario) via Fabric REST API
- Ejecución de 5 queries DAX equivalentes a las SQL del proyecto hermano
- Cold medido (1 pasada por endpoint × query) seguido de warm medido (3 repeticiones), con flag `--refresh` opcional para refrescar todos los datasets antes del cold
- Seis escenarios físicos: 3 configs de Lakehouse + 1 Warehouse + 2 fragmentados; **`dl_lakehouse_frag` se aprovisiona pero no se benchmarca** (su refresco Direct Lake falla por el exceso de ficheros Parquet)
- Exportación de resultados a CSV y JSON
- Análisis comparativo entre los cinco escenarios Direct Lake benchmarcados

### Fuera del alcance
- Generación e ingesta de datos (ya realizada en fablab-sql-endpoint)
- Comparación directa de resultados con fablab-sql-endpoint (proyectos independientes)
- Optimización de capacidad Fabric
- Queries de escritura o modificación del modelo semántico
- Row-Level Security u otras políticas de seguridad

---

## 4. Entornos de Fabric

| Recurso | Workspace | Nombre | Tipo |
|---|---|---|---|
| Workspace de modelos semánticos | — | `FabLab_Direct_Lake` (configurable) | Fabric Workspace |
| Workspace de datos | — | `FabLab_SQL_Endpoint` (configurable) | Fabric Workspace |
| Lakehouse | `FabLab_SQL_Endpoint` | `LH_01` (configurable) | Fabric Lakehouse |
| Warehouse | `FabLab_SQL_Endpoint` | `WH_01` (configurable) | Fabric Warehouse |
| Capacidad | — | F64 de pruebas, West Europe (siempre activa durante el benchmark) | Fabric Capacity |

Los modelos semánticos se crean en el workspace `FabLab_Direct_Lake`, pero bindan directamente al Lakehouse y al Warehouse del workspace `FabLab_SQL_Endpoint` mediante sus GUIDs de artefacto (cross-workspace Direct Lake on OneLake binding).

**Todos los modelos usan Direct Lake on OneLake**: la expresión M del `DatabaseQuery` usa el conector `AzureStorage.DataLake` apuntando a la URL de OneLake:
```m
let
    Source = AzureStorage.DataLake(
        "https://onelake.dfs.fabric.microsoft.com/{DATA_WORKSPACE_ID}/{artifact_id}",
        [HierarchicalNavigation=true])
in
    Source
```
donde `{DATA_WORKSPACE_ID}` es el workspace `FabLab_SQL_Endpoint` y `{artifact_id}` es el GUID del Lakehouse o Warehouse. Los ficheros Delta se leen directamente desde OneLake, sin pasar por el SQL analytics endpoint. Esto los distingue de Direct Lake on SQL (que usaría `Sql.Database()` u `OneLake.SqlAnalytics()`), que no se usa en este proyecto. La navegación al schema se declara en cada tabla via `schemaName` en el entity partition, no en la expresión M.

El script de aprovisionamiento construye la expresión M de cada partición con el GUID de artefacto explícito (no nombre) para garantizar el binding cross-workspace.

---

## 5. Dataset: TPC-DS (ya ingestado)

Se utilizan los mismos datos TPC-DS SF100 (~100 GB) ingestados por `fablab-sql-endpoint`. Las tablas y schemas están ya disponibles en OneLake.

### Tablas utilizadas (8)

| Tabla | Tipo |
|---|---|
| `store_sales` | Fact |
| `date_dim` | Dimensión |
| `item` | Dimensión |
| `store` | Dimensión |
| `customer` | Dimensión |
| `customer_demographics` | Dimensión |
| `promotion` | Dimensión |
| `household_demographics` | Dimensión |

### Schemas disponibles en el Lakehouse (`LH_01`)

| Schema | Descripción |
|---|---|
| `benchmark_default` | Sin partición, sin V-Order |
| `benchmark_partitioned` | `PARTITION BY ss_sold_date_sk` |
| `benchmark_vorder` | V-Order habilitado en escritura |
| `benchmark_frag` | `store_sales` fragmentada (~28.8K ficheros de 10K filas) |

### Schema en el Warehouse (`WH_01`)

| Schema | Descripción |
|---|---|
| `benchmark` | Configuración estándar |
| `benchmark_frag` | `store_sales` fragmentada (~28.8K ficheros) |

---

## 6. Modelos semánticos Direct Lake (6)

Se crea un modelo semántico por escenario. Cada modelo tiene las mismas 8 tablas y relaciones, pero el binding a las tablas Delta varía según el schema y la fuente (Lakehouse vs Warehouse).

| Endpoint ID | Nombre del modelo | Fuente | Schema |
|---|---|---|---|
| `dl_lakehouse_default` | `SM_DL_LH_Default` | Lakehouse `LH_01` | `benchmark_default` |
| `dl_lakehouse_partitioned` | `SM_DL_LH_Partitioned` | Lakehouse `LH_01` | `benchmark_partitioned` |
| `dl_lakehouse_vorder` | `SM_DL_LH_VOrder` | Lakehouse `LH_01` | `benchmark_vorder` |
| `dl_warehouse` | `SM_DL_WH` | Warehouse `WH_01` | `benchmark` |
| `dl_lakehouse_frag` ⚠ | `SM_DL_LH_Frag` | Lakehouse `LH_01` | `benchmark_frag` |
| `dl_warehouse_frag` | `SM_DL_WH_Frag` | Warehouse `WH_01` | `benchmark_frag` |

> ⚠ **`dl_lakehouse_frag` se aprovisiona pero queda fuera del benchmark**: su tabla Delta tiene ~28.8K ficheros Parquet pequeños (sin OPTIMIZE) y el refresco Direct Lake falla. El script `setup_semantic_models.py` lo crea y trata el fallo de refresco como un warning. `dl_warehouse_frag` sí se benchmarca porque el Warehouse aplica auto-compactación periódica y consolida la tabla a ~139 ficheros.

### Relaciones del modelo semántico

| Tabla origen | Columna FK | Tabla destino | Columna PK | Cardinalidad |
|---|---|---|---|---|
| `store_sales` | `ss_sold_date_sk` | `date_dim` | `d_date_sk` | Many-to-One |
| `store_sales` | `ss_item_sk` | `item` | `i_item_sk` | Many-to-One |
| `store_sales` | `ss_store_sk` | `store` | `s_store_sk` | Many-to-One |
| `store_sales` | `ss_customer_sk` | `customer` | `c_customer_sk` | Many-to-One |
| `store_sales` | `ss_cdemo_sk` | `customer_demographics` | `cd_demo_sk` | Many-to-One |
| `store_sales` | `ss_promo_sk` | `promotion` | `p_promo_sk` | Many-to-One |
| `store_sales` | `ss_hdemo_sk` | `household_demographics` | `hd_demo_sk` | Many-to-One |

### Creación de modelos

Los modelos se crean mediante `provision/setup_semantic_models.py`, que:
1. Lee variables de entorno (`SM_WORKSPACE_ID`, `DATA_WORKSPACE_ID`, `FABRIC_LAKEHOUSE_ID`, `FABRIC_WAREHOUSE_ID`)
2. Para cada escenario, construye la definición TMDL parametrizada (schema + binding lakehouse/warehouse)
3. Despliega el modelo via `POST /v1/workspaces/{id}/semanticModels` (Fabric REST API, `az rest`)
4. Lanza un refresco Direct Lake (`POST /v1.0/myorg/groups/{id}/datasets/{id}/refreshes`) y espera a que termine; un fallo de refresco es fatal salvo para `dl_lakehouse_frag`, donde se permite el fallo (warning). El paso se puede saltar con `--no-refresh`.
5. Imprime los IDs generados para añadir al `.env`

---

## 7. Queries de benchmark (DAX)

Cinco queries DAX, equivalentes funcionales de las cinco SQL de `fablab-sql-endpoint`:

### Q1 — Agregación simple
- **SQL equiv.**: Q1 de fablab-sql-endpoint (TPC-DS Q29)
- **DAX**: `SUMMARIZECOLUMNS` con filtro `d_year = 2001`, agrupando por tienda y mes
- **Archivo**: `dax/q01_simple_agg.dax`

### Q2 — Join grande (star schema)
- **SQL equiv.**: Q2 (TPC-DS Q19)
- **DAX**: `SUMMARIZECOLUMNS` multi-tabla con filtros de categoría y año
- **Archivo**: `dax/q02_large_join.dax`

### Q3 — Top N con filtros selectivos
- **SQL equiv.**: Q3 (TPC-DS Q6/Q42)
- **DAX**: `TOPN` + `CALCULATETABLE` con filtros de categoría y trimestre
- **Archivo**: `dax/q03_top_n_selective.dax`

### Q4 — Query compleja tipo TPC-DS
- **SQL equiv.**: Q4 (TPC-DS Q72/Q14, CTEs + subqueries)
- **DAX**: Variables (`VAR`) para calcular ventas en promoción vs total, `ADDCOLUMNS` + `FILTER`
- **Archivo**: `dax/q04_complex_tpcds.dax`

### Q5 — Función ventana analítica
- **SQL equiv.**: Q5 (TPC-DS Q35/Q86, RANK + NTILE)
- **DAX**: `ADDCOLUMNS` + `RANKX` + `SUMX` running total
- **Archivo**: `dax/q05_window_function.dax`

---

## 8. Matriz de pruebas

```
Endpoints:    dl_lakehouse_default | dl_lakehouse_partitioned | dl_lakehouse_vorder
              dl_warehouse | dl_warehouse_frag
              (dl_lakehouse_frag se aprovisiona pero NO se benchmarca)
Scale factor: SF100 (único)
Queries:      Q1 | Q2 | Q3 | Q4 | Q5
Caché:        cold medido (1 pasada) | warm medido (3 reps) | --refresh opcional
```

**Total de ejecuciones medidas**:
- Cold: 5 endpoints × 5 queries × 1 pasada = **25 ejecuciones** (`cache_mode="cold"`, `repetition=0`)
- Warm: 5 endpoints × 5 queries × 3 reps = **75 ejecuciones** (`cache_mode="warm"`, `repetition=1..3`)
- **Total: 100 ejecuciones medidas y guardadas**

### Orden de ejecución

```
0. (Opcional, con flag --refresh) refrescar cada dataset Direct Lake
   → garantiza estado en frío real antes del bloque cold
1. Bloque cold: ejecutar todos los (endpoint × query) UNA vez
   → MIDIENDO cada ejecución (cache_mode="cold", repetition=0)
2. Bloque warm: ejecutar todos los (endpoint × query) 3 veces
   → MIDIENDO cada ejecución (cache_mode="warm", repetition=1..3)
```

> **Nota:** La capacidad Fabric permanece **siempre activa** durante todo el benchmark.
> No se realizan pausas ni reanudaciones.

---

## 9. Métricas capturadas

Por cada ejecución individual (bloques cold y warm):

| Campo | Tipo | Descripción |
|---|---|---|
| `run_id` | UUID | Identificador único de la ejecución |
| `timestamp` | datetime | Momento de inicio |
| `endpoint` | string | ID del endpoint (uno de los 6) |
| `scale_factor` | string | `SF100` |
| `query_id` | string | `q01`–`q05` |
| `cache_mode` | string | `cold` (rep=0) o `warm` (rep=1..N) |
| `repetition` | int | Número de repetición (0 para cold, 1..N para warm) |
| `elapsed_ms` | float | Tiempo transcurrido en milisegundos (client-side) |
| `rows_returned` | int | Número de filas devueltas por la query DAX |
| `status` | string | `success`, `error`, `timeout` |
| `error_message` | string | Mensaje de error (si aplica) |

**Salida**: `results/benchmark_{timestamp}.csv` y `results/benchmark_{timestamp}.json`

---

## 10. Estructura del proyecto

```
fablab-direct-lake/
├── .github/
│   └── copilot-instructions.md    # Instrucciones para GitHub Copilot (inglés)
├── specs/
│   └── especificaciones.md        # Este documento
├── provision/
│   ├── setup_semantic_models.py   # Crea 6 modelos Direct Lake via Fabric REST API + refresca
│   └── capacity_manager.py        # Pausa/reanudación de capacidad (mismo que fablab-sql-endpoint)
├── tmdl/                          # Plantillas TMDL parametrizables
│   ├── model.tmdl
│   ├── tables/
│   │   ├── StoreSales.tmdl
│   │   ├── DateDim.tmdl
│   │   ├── Item.tmdl
│   │   ├── Store.tmdl
│   │   ├── Customer.tmdl
│   │   ├── CustomerDemographics.tmdl
│   │   ├── Promotion.tmdl
│   │   └── HouseholdDemographics.tmdl
│   └── relationships.tmdl
├── dax/
│   ├── q01_simple_agg.dax
│   ├── q02_large_join.dax
│   ├── q03_top_n_selective.dax
│   ├── q04_complex_tpcds.dax
│   └── q05_window_function.dax
├── benchmark/
│   ├── runner.py                  # Ejecutor principal (cold + warm, --refresh opcional)
│   ├── config.yaml                # Matriz de pruebas
│   ├── connection.py              # DAX via Power BI REST API executeQueries
│   └── utils.py                  # Timer, logging, serialización (RunResult)
├── analysis/
│   └── analyze_results.ipynb     # Análisis comparativo entre los 6 escenarios
├── results/                       # Salida CSV/JSON (incluida en el repositorio)
├── .env.example                   # Plantilla de variables de entorno
├── .gitignore
└── requirements.txt
```

---

## 11. Dependencias técnicas

| Dependencia | Uso |
|---|---|
| `requests` | Llamadas a Power BI REST API (`executeQueries`) |
| `pyyaml` | Lectura de `config.yaml` |
| `python-dotenv` | Carga de variables de entorno desde `.env` |
| `pandas` | Procesamiento de resultados y análisis en notebooks |
| `matplotlib` / `seaborn` | Visualización en el notebook de análisis |
| Azure CLI (`az`) | Autenticación y creación de modelos semánticos via `az rest` |

---

## 12. Variables de entorno

### Workspace de modelos semánticos

| Variable | Descripción |
|---|---|
| `SM_WORKSPACE_NAME` | Nombre del workspace donde se despliegan los modelos semánticos (`FabLab_Direct_Lake`) |
| `SM_WORKSPACE_ID` | GUID del workspace de modelos semánticos — usado por el script de aprovisionamiento y por el runner para `executeQueries` |

### Workspace de datos (Lakehouse + Warehouse)

| Variable | Descripción |
|---|---|
| `DATA_WORKSPACE_NAME` | Nombre del workspace de datos (`FabLab_SQL_Endpoint`) |
| `DATA_WORKSPACE_ID` | GUID del workspace de datos — parte de la URL OneLake en la expresión M del TMDL |
| `FABRIC_LAKEHOUSE_NAME` | Nombre del Lakehouse (referencia; no usado en código) |
| `FABRIC_LAKEHOUSE_ID` | GUID del Lakehouse — combinado con `DATA_WORKSPACE_ID` para construir la URL OneLake (`https://onelake.dfs.fabric.microsoft.com/{DATA_WORKSPACE_ID}/{FABRIC_LAKEHOUSE_ID}`) |
| `FABRIC_WAREHOUSE_NAME` | Nombre del Warehouse (referencia; no usado en código) |
| `FABRIC_WAREHOUSE_ID` | GUID del Warehouse — combinado con `DATA_WORKSPACE_ID` para construir la URL OneLake (`https://onelake.dfs.fabric.microsoft.com/{DATA_WORKSPACE_ID}/{FABRIC_WAREHOUSE_ID}`) |

### Modelos semánticos (se obtienen ejecutando `provision/setup_semantic_models.py`)

| Variable | Descripción |
|---|---|
| `SM_DL_LH_DEFAULT_ID` | Dataset GUID — `dl_lakehouse_default` |
| `SM_DL_LH_PARTITIONED_ID` | Dataset GUID — `dl_lakehouse_partitioned` |
| `SM_DL_LH_VORDER_ID` | Dataset GUID — `dl_lakehouse_vorder` |
| `SM_DL_WH_ID` | Dataset GUID — `dl_warehouse` |
| `SM_DL_LH_FRAG_ID` | Dataset GUID — `dl_lakehouse_frag` (aprovisionado pero excluido del benchmark) |
| `SM_DL_WH_FRAG_ID` | Dataset GUID — `dl_warehouse_frag` |

---

## 13. Convención de autoría en Git

| Tipo de archivo | Autor del commit | Co-autor |
|---|---|---|
| `specs/`, `.github/copilot-instructions.md` | Nelson López `<nelson.lopez@dataxbi.com>` | `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>` |
| Todo el código (`provision/`, `benchmark/`, `tmdl/`, `dax/`, `analysis/`) | `GitHub Copilot <223556219+Copilot@users.noreply.github.com>` | — |

### Protocolo de actualización de documentación
Cada vez que se apruebe una modificación del plan:
1. Actualizar este documento (`specs/especificaciones.md`)
2. Actualizar `.github/copilot-instructions.md`
3. Hacer commit de la documentación actualizada **antes** del commit de código

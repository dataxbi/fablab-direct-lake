# GitHub Copilot Instructions — FabLab Direct Lake Benchmark

## Project Overview

This project benchmarks the performance of **Microsoft Fabric Direct Lake** semantic models by executing DAX queries against TPC-DS data stored in OneLake. It is the Direct Lake companion to `fablab-sql-endpoint`, using the same data and the same six configurations, but measuring DAX query latency via the Power BI REST API instead of SQL via ODBC.

The benchmark protocol uses a **cold + warm** approach: each query is run once and measured (`cache_mode="cold"`, `repetition=0`), then run N times measured as warm (`cache_mode="warm"`, `repetition=1..N`). An optional `--refresh` flag refreshes every dataset before the cold block to guarantee a true cold-cache state. The Fabric capacity remains **always active** — no pause/resume cycle.

The goal is to produce objective latency metrics across six Direct Lake scenarios that inform decisions about Direct Lake performance under different Lakehouse configurations and fragmentation levels.

---

## Repository Layout

```
fablab-direct-lake/
├── .github/copilot-instructions.md   ← this file
├── specs/especificaciones.md         ← authoritative spec (Spanish)
├── provision/
│   ├── setup_semantic_models.py      ← create 6 Direct Lake semantic models via Fabric REST API + TMDL
│   └── capacity_manager.py           ← pause/resume helper (kept for reference, NOT used by runner)
├── tmdl/                             ← TMDL templates for Direct Lake semantic models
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
│   ├── q01_simple_agg.dax            ← TPC-DS Q29 equivalent
│   ├── q02_large_join.dax            ← TPC-DS Q19 equivalent
│   ├── q03_top_n_selective.dax       ← TPC-DS Q6/Q42 equivalent
│   ├── q04_complex_tpcds.dax         ← TPC-DS Q72/Q14 equivalent (VAR + CALCULATE)
│   └── q05_window_function.dax       ← TPC-DS Q35/Q86 equivalent (RANKX + SUMX)
├── benchmark/
│   ├── runner.py                     ← main benchmark executor
│   ├── config.yaml                   ← test matrix definition
│   ├── connection.py                 ← DAX execution via Power BI REST API executeQueries
│   └── utils.py                      ← timer, logging, result serialization
├── analysis/
│   └── analyze_results.ipynb         ← comparison charts across the 6 Direct Lake scenarios
├── results/                          ← CSV/JSON output (committed to repo)
├── .env.example                      ← environment variable template
├── .gitignore
└── requirements.txt
```

---

## Direct Lake Endpoints Under Test

| Endpoint ID | Semantic Model | Source | Schema |
|---|---|---|---|
| `dl_lakehouse_default` | `SM_DL_LH_Default` | Lakehouse `LH_01` | `benchmark_default` |
| `dl_lakehouse_partitioned` | `SM_DL_LH_Partitioned` | Lakehouse `LH_01` | `benchmark_partitioned` |
| `dl_lakehouse_vorder` | `SM_DL_LH_VOrder` | Lakehouse `LH_01` | `benchmark_vorder` |
| `dl_warehouse` | `SM_DL_WH` | Warehouse `WH_01` | `benchmark` |
| `dl_warehouse_frag` | `SM_DL_WH_Frag` | Warehouse `WH_01` | `benchmark_frag` |

> _Provisioned but excluded from the benchmark_: `dl_lakehouse_frag` (`SM_DL_LH_Frag`, Lakehouse `LH_01`, schema `benchmark_frag`). Its Direct Lake refresh fails because the underlying Delta table has too many small Parquet files (no OPTIMIZE). The model is created for reproducibility but no DAX queries run against it.

---

## Test Matrix

- **Scale factor**: SF100 only (~100 GB)
- **Queries**: Q1–Q5 (see `dax/`)
- **Cache protocol**: cold (1 measured pass per endpoint × query) + warm (3 measured repetitions). Optional `--refresh` flag refreshes datasets first.
- **Total measured executions**: 100 (5 endpoints × 5 queries × (1 cold + 3 warm))
- **Capacity**: always active — no pause/resume

### Execution Order
```
1. (Optional `--refresh`) refresh all endpoint datasets — guarantees true cold state
2. Cold block: run all (endpoint × query) once — TIMED, saved (`cache_mode="cold"`, `rep=0`)
3. Warm block: run all (endpoint × query) 3 times — TIMED, saved (`cache_mode="warm"`, `rep=1..3`)
```

---

## Key Design Decisions

1. **DAX via Power BI REST API** — `POST /v1.0/myorg/groups/{groupId}/datasets/{datasetId}/executeQueries`. Returns JSON response; row count extracted from `results[0].tables[0].rows`. No ODBC driver needed.
2. **Direct Lake on OneLake — cross-workspace binding via TMDL** — All six semantic models use **Direct Lake on OneLake**: the `AzureStorage.DataLake("https://onelake.dfs.fabric.microsoft.com/{DATA_WORKSPACE_ID}/{artifact_id}", [HierarchicalNavigation=true])` connector reads Delta files directly from OneLake, bypassing the SQL analytics endpoint entirely. This is distinct from Direct Lake on SQL (`Sql.Database()` / `OneLake.SqlAnalytics()`), which is NOT used here. Models are deployed to workspace `FabLab_Direct_Lake` but bind to Lakehouse/Warehouse data in workspace `FabLab_SQL_Endpoint` (identified by `DATA_WORKSPACE_ID`) using explicit artifact GUIDs (not friendly names) for reliable cross-workspace binding. The `{DATASOURCE_FUNCTION}` placeholder in `model.tmdl` is replaced at provision time by `setup_semantic_models.py` with the full `AzureStorage.DataLake(...)` call. Schema resolution is handled per-table via `schemaName` in the entity partition (NOT in the M expression). Each table uses an entity-type partition (`mode: directLake`, `entityName`, `schemaName`, `expressionSource: DatabaseQuery`), which is the standard TMDL form for Direct Lake on OneLake.
3. **Authentication via Azure CLI** — `az account get-access-token --resource https://analysis.windows.net/powerbi/api`. Same pattern as `fablab-sql-endpoint`, different resource scope.
4. **Cold + warm protocol** — the first execution per (endpoint × query) is measured as `cache_mode="cold"` (rep=0); the next 3 are measured as `cache_mode="warm"` (rep=1..3). Capacity always stays active; no pause/resume needed. The runner accepts `--refresh` to refresh every dataset before the cold block (true cold state).
5. **Secrets via environment variables only** — never hardcoded. See `.env.example`.
6. **Six separate semantic models** — one per scenario. Each has identical schema (8 tables, 7 relationships) but different Delta table binding (schema name + lakehouse vs warehouse source).
7. **DAX queries are schema-agnostic** — unlike SQL queries with `_S_` placeholder, DAX queries reference table names directly (e.g. `'StoreSales'`). The schema context is embedded in the semantic model binding, not in the query text.
8. **`runner.py --endpoints` flag** — same as `fablab-sql-endpoint`. Pass endpoint IDs to run only a subset.
9. **`cache_mode` is `cold` or `warm`** — first execution per (endpoint × query) is recorded as `cold` (rep=0); subsequent measured repetitions are `warm` (rep=1..N). Both are saved to results CSV/JSON.
10. **Results committed to repo** — `results/benchmark_{timestamp}.csv` and `results/benchmark_{timestamp}.json`.

---

## Semantic Model TMDL Structure

Each model has:
- 8 tables bound to OneLake Delta tables in **Direct Lake on OneLake** mode
- 7 relationships (all Many-to-One from `store_sales` to dimension tables)
- No measures (DAX queries use ad-hoc `EVALUATE` statements)
- Compatibility level 1604+ (required for Direct Lake)
- Connector: `AzureStorage.DataLake("https://onelake.dfs.fabric.microsoft.com/{DATA_WORKSPACE_ID}/{artifact_id}", [HierarchicalNavigation=true])` — reads Delta files from OneLake directly (works for both Lakehouse and Warehouse artifacts)
- Partition type: `entity` with `mode: directLake`, `entityName`, `schemaName`, `expressionSource: DatabaseQuery`

Table name mapping (semantic model → Delta table):

| Semantic Model Table | Delta Table Name |
|---|---|
| `StoreSales` | `store_sales` |
| `DateDim` | `date_dim` |
| `Item` | `item` |
| `Store` | `store` |
| `Customer` | `customer` |
| `CustomerDemographics` | `customer_demographics` |
| `Promotion` | `promotion` |
| `HouseholdDemographics` | `household_demographics` |

---

## Metrics Captured Per Execution

| Field | Type | Description |
|---|---|---|
| `run_id` | UUID | Unique execution identifier |
| `timestamp` | datetime | Start time of the execution |
| `endpoint` | string | One of the 5 benchmarked endpoint IDs |
| `scale_factor` | string | `SF100` |
| `query_id` | string | `q01`–`q05` |
| `cache_mode` | string | `cold` (rep=0) or `warm` (rep=1..N) |
| `repetition` | int | Repetition number (0 for cold, 1..N for warm) |
| `elapsed_ms` | float | Client-side elapsed time in milliseconds |
| `rows_returned` | int | Number of rows in the DAX result set |
| `status` | string | `success`, `error`, or `timeout` |
| `error_message` | string | Error message if status is not `success` |

---

## Environment Variables

Two Fabric workspaces are involved: the **semantic models workspace** (`FabLab_Direct_Lake`) and the **data workspace** (`FabLab_SQL_Endpoint`, already provisioned by `fablab-sql-endpoint`).

| Variable | Used in code | Description |
|---|---|---|
| `SM_WORKSPACE_NAME` | No (reference) | Name of the SM workspace (`FabLab_Direct_Lake`) |
| `SM_WORKSPACE_ID` | **Yes** | GUID of the SM workspace — used by `setup_semantic_models.py` and `config.yaml` (`powerbi_group_id`) |
| `DATA_WORKSPACE_NAME` | No (reference) | Name of the data workspace (`FabLab_SQL_Endpoint`) |
| `DATA_WORKSPACE_ID` | **Yes** | GUID of the data workspace — combined with artifact ID to build the OneLake URL in the TMDL M expression |
| `FABRIC_LAKEHOUSE_NAME` | No (reference) | Lakehouse item name (`LH_01`) |
| `FABRIC_LAKEHOUSE_ID` | **Yes** | Lakehouse GUID — combined with `DATA_WORKSPACE_ID` to form `https://onelake.dfs.fabric.microsoft.com/{DATA_WORKSPACE_ID}/{id}` |
| `FABRIC_WAREHOUSE_NAME` | No (reference) | Warehouse item name (`WH_01`) |
| `FABRIC_WAREHOUSE_ID` | **Yes** | Warehouse GUID — combined with `DATA_WORKSPACE_ID` to form `https://onelake.dfs.fabric.microsoft.com/{DATA_WORKSPACE_ID}/{id}` |
| `SM_DL_LH_DEFAULT_ID` | **Yes** | Dataset GUID — `dl_lakehouse_default` |
| `SM_DL_LH_PARTITIONED_ID` | **Yes** | Dataset GUID — `dl_lakehouse_partitioned` |
| `SM_DL_LH_VORDER_ID` | **Yes** | Dataset GUID — `dl_lakehouse_vorder` |
| `SM_DL_WH_ID` | **Yes** | Dataset GUID — `dl_warehouse` |
| `SM_DL_LH_FRAG_ID` | **Yes** | Dataset GUID — `dl_lakehouse_frag` (provisioned but excluded from benchmark) |
| `SM_DL_WH_FRAG_ID` | **Yes** | Dataset GUID — `dl_warehouse_frag` |

`TENANT_ID` is **not needed** — authentication is handled entirely by `az account get-access-token` using the active `az login` session.

---

## Git Authorship Convention

| File type | Commit author | Co-author |
|---|---|---|
| `specs/`, `.github/copilot-instructions.md` | Nelson López `<nelson.lopez@dataxbi.com>` | `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>` |
| All code (`provision/`, `tmdl/`, `benchmark/`, `dax/`, `analysis/`) | `GitHub Copilot <223556219+Copilot@users.noreply.github.com>` | — |

### Documentation update protocol
Every time a plan change is approved:
1. Update `specs/especificaciones.md`
2. Update this file accordingly
3. Commit documentation **before** committing code

---

## Code Style Guidelines

- Python 3.14 (use the `py` launcher on Windows: `py -m ...`)
- Virtual environment: `.venv/` (created with `py -m venv .venv`)
- Dependencies managed in `requirements.txt`
- Follow PEP 8; use type hints where practical
- Use `python-dotenv` to load `.env` — never hardcode secrets
- Use `logging` module (not `print`) in all scripts except interactive CLIs
- All scripts must support `--help` and document their arguments
- DAX files must include a header comment with query ID, SQL equivalent reference, and a brief description

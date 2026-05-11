# GitHub Copilot Instructions — FabLab Direct Lake Benchmark

## Project Overview

This project benchmarks the performance of **Microsoft Fabric Direct Lake** semantic models by executing DAX queries against TPC-DS data stored in OneLake. It is the Direct Lake companion to `fablab-sql-endpoint`, using the same data, same six configurations, and the same cold/warm cache protocol — but measuring DAX query latency via the Power BI REST API instead of SQL via ODBC.

The goal is to produce objective latency metrics across six Direct Lake scenarios that inform decisions about Direct Lake performance under different Lakehouse configurations and fragmentation levels.

---

## Repository Layout

```
fablab-direct-lake/
├── .github/copilot-instructions.md   ← this file
├── specs/especificaciones.md         ← authoritative spec (Spanish)
├── provision/
│   ├── setup_semantic_models.py      ← create 6 Direct Lake semantic models via Fabric REST API + TMDL
│   └── capacity_manager.py           ← pause/resume Fabric capacity with polling (same as fablab-sql-endpoint)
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
| `dl_lakehouse_frag` | `SM_DL_LH_Frag` | Lakehouse `LH_01` | `benchmark_frag` |
| `dl_warehouse_frag` | `SM_DL_WH_Frag` | Warehouse `WH_01` | `benchmark_frag` |

---

## Test Matrix

- **Scale factor**: SF100 only (~100 GB)
- **Queries**: Q1–Q5 (see `dax/`)
- **Cache modes**: cold (first run after capacity resume), warm (3 repetitions on hot capacity)
- **Total executions**: 120 (cold: 30, warm: 90) + 1 capacity pause/resume cycle

### Execution Order
```
1. Pause Fabric capacity → poll until Paused  (flush caches)
2. Resume Fabric capacity → poll until Active
3. Cold block: run all (endpoint × query) once — true cold cache
4. Warm block: run all (endpoint × query) 3 times — hot cache
5. Pause Fabric capacity → poll until Paused
```

---

## Key Design Decisions

1. **DAX via Power BI REST API** — `POST /v1.0/myorg/groups/{groupId}/datasets/{datasetId}/executeQueries`. Returns JSON response; row count extracted from `results[0].tables[0].rows`. No ODBC driver needed.
2. **Direct Lake binding via TMDL** — each semantic model is defined in TMDL format (plain text), parametrized by `schemaName` and `entitySource` (lakehouse vs warehouse). Deployed via Fabric Items API (`az rest`).
3. **Authentication via Azure CLI** — `az account get-access-token --resource https://analysis.windows.net/powerbi/api`. Same pattern as `fablab-sql-endpoint`, different resource scope.
4. **Cold cache via capacity pause/resume** — identical to `fablab-sql-endpoint`. `capacity_manager.py` is copied unchanged.
5. **Secrets via environment variables only** — never hardcoded. See `.env.example`.
6. **Six separate semantic models** — one per scenario. Each has identical schema (8 tables, 7 relationships) but different Delta table binding (schema name + lakehouse vs warehouse source).
7. **DAX queries are schema-agnostic** — unlike SQL queries with `_S_` placeholder, DAX queries reference table names directly (e.g. `'StoreSales'`). The schema context is embedded in the semantic model binding, not in the query text.
8. **`runner.py --endpoints` flag** — same as `fablab-sql-endpoint`. Pass endpoint IDs to run only a subset.
9. **`--warm-only` flag** — skip pause/resume and cold block, run only warm block.
10. **Results committed to repo** — `results/benchmark_{timestamp}.csv` and `results/benchmark_{timestamp}.json`.

---

## Semantic Model TMDL Structure

Each model has:
- 8 tables bound to OneLake Delta tables in Direct Lake mode
- 7 relationships (all Many-to-One from `store_sales` to dimension tables)
- No measures (DAX queries use ad-hoc `EVALUATE` statements)
- Compatibility level 1604+ (required for Direct Lake)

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
| `endpoint` | string | One of the 6 endpoint IDs |
| `scale_factor` | string | `SF100` |
| `query_id` | string | `q01`–`q05` |
| `cache_mode` | string | `cold` or `warm` |
| `repetition` | int | Repetition number (1, 2, 3) |
| `elapsed_ms` | float | Client-side elapsed time in milliseconds |
| `rows_returned` | int | Number of rows in the DAX result set |
| `status` | string | `success`, `error`, or `timeout` |
| `error_message` | string | Error message if status is not `success` |

---

## Environment Variables

| Variable | Description |
|---|---|
| `FABRIC_WORKSPACE_NAME` | Fabric workspace name |
| `FABRIC_WORKSPACE_ID` | Workspace GUID |
| `FABRIC_LAKEHOUSE_NAME` | Lakehouse item name |
| `FABRIC_LAKEHOUSE_ID` | Lakehouse item GUID |
| `FABRIC_WAREHOUSE_NAME` | Warehouse item name |
| `FABRIC_WAREHOUSE_ID` | Warehouse item GUID |
| `FABRIC_CAPACITY_ID` | Fabric capacity GUID |
| `FABRIC_CAPACITY_NAME` | ARM capacity name (for suspend/resume) |
| `AZURE_SUBSCRIPTION_ID` | Azure subscription ID |
| `AZURE_RESOURCE_GROUP` | Resource group containing the capacity |
| `TENANT_ID` | Azure AD tenant ID |
| `SM_DL_LH_DEFAULT_ID` | Dataset GUID — `dl_lakehouse_default` |
| `SM_DL_LH_PARTITIONED_ID` | Dataset GUID — `dl_lakehouse_partitioned` |
| `SM_DL_LH_VORDER_ID` | Dataset GUID — `dl_lakehouse_vorder` |
| `SM_DL_WH_ID` | Dataset GUID — `dl_warehouse` |
| `SM_DL_LH_FRAG_ID` | Dataset GUID — `dl_lakehouse_frag` |
| `SM_DL_WH_FRAG_ID` | Dataset GUID — `dl_warehouse_frag` |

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

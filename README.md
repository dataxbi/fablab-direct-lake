# FabLab Direct Lake Benchmark

Performance benchmark for **Microsoft Fabric Direct Lake** semantic models, using TPC-DS-inspired DAX queries over the same SF100 data as [`fablab-sql-endpoint`](https://github.com/dataxbi/fablab-sql-endpoint).

## What this benchmarks

Six Direct Lake semantic models are provisioned, but **only five are benchmarked** — `dl_lakehouse_frag` is excluded because the Direct Lake refresh fails on the heavily fragmented Lakehouse table (no OPTIMIZE).

| Endpoint | Source | Schema |
|----------|--------|--------|
| `dl_lakehouse_default` | Lakehouse `LH_01` | `benchmark_default` — no partition, no V-Order |
| `dl_lakehouse_partitioned` | Lakehouse `LH_01` | `benchmark_partitioned` — `PARTITION BY ss_sold_date_sk` |
| `dl_lakehouse_vorder` | Lakehouse `LH_01` | `benchmark_vorder` — V-Order enabled at write time |
| `dl_warehouse` | Warehouse `WH_01` | `benchmark` — standard configuration |
| `dl_warehouse_frag` | Warehouse `WH_01` | `benchmark_frag` — fragmented `store_sales` (auto-compacted by WH) |

> _Provisioned but excluded_: `dl_lakehouse_frag` (Lakehouse `LH_01`, schema `benchmark_frag` with ~28.8K Parquet files). The model is created so the scenario remains reproducible, but its refresh failure means it is not part of the benchmark matrix.

Five TPC-DS-inspired DAX queries are run at **SF100 (~100 GB)** scale with a **cold + warm** protocol:
- **Cold** — each query runs once and is **measured** (`cache_mode="cold"`, `repetition=0`). Captures the cost of the first hit on a fresh Direct Lake cache.
- **Warm** — 3 measured repetitions per query/endpoint combination (`cache_mode="warm"`, `repetition=1..3`).
- Optional `--refresh` flag refreshes every dataset before the cold block to guarantee a true cold state.

The Fabric capacity stays **always active** — no pause/resume cycle.

---

## Repository layout

```
fablab-direct-lake/
├── provision/          ← Create Direct Lake semantic models via Fabric REST API + TMDL
├── tmdl/               ← TMDL templates for the semantic models (8 TPC-DS tables)
├── dax/                ← Five benchmark DAX queries (q01–q05)
├── benchmark/          ← Main runner, config, connection and utilities
├── analysis/           ← Results analysis notebook (charts + statistics)
├── results/            ← Output CSV/JSON files (committed to repo)
├── specs/              ← Authoritative project specification (Spanish)
├── .env.example        ← Environment variable template
└── requirements.txt
```

---

## Prerequisites

- Python 3.14+ (`py` launcher on Windows)
- [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli) — `az login` for authentication
- TPC-DS data already ingested in OneLake (by `fablab-sql-endpoint`)

```powershell
# Create and activate virtual environment
py -m venv .venv
.venv\Scripts\Activate.ps1

# Install Python dependencies
pip install -r requirements.txt

# Authenticate
az login
```

Copy `.env.example` to `.env` and fill in the values.

---

## End-to-end workflow

```
1. provision/setup_semantic_models.py  → create 6 Direct Lake semantic models
2. benchmark/runner.py                 → run benchmark (cold + warm blocks)
3. analysis/analyze_results.ipynb      → compare results across Direct Lake scenarios
```

---

## Running the benchmark

```powershell
# Full benchmark (cold + warm)
py benchmark/runner.py

# Refresh datasets first to guarantee a true cold-cache measurement
py benchmark/runner.py --refresh

# Specific endpoints only
py benchmark/runner.py --endpoints dl_warehouse dl_warehouse_frag

# Dry run (no actual queries executed)
py benchmark/runner.py --dry-run
```

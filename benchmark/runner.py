"""
benchmark/runner.py
Main TPC-DS benchmark runner for Fabric Direct Lake semantic models.

Execution order per scale-factor block:
  1. (Optional, with --refresh) Refresh every endpoint dataset to guarantee
     a true cold cache state.
  2. Cold block: run all (endpoint × query) once — TIMED, saved with
     cache_mode="cold", repetition=0.
  3. Warm block: run all (endpoint × query) N times — TIMED, saved with
     cache_mode="warm", repetition=1..N.

The Fabric capacity is assumed to be always active. No pause/resume is performed.

Usage:
    py benchmark/runner.py [--config benchmark/config.yaml] [--sf SF10 SF100]
                           [--endpoints dl_warehouse dl_warehouse_frag]
                           [--refresh] [--dry-run]
"""

import argparse
import logging
import os
import sys
from pathlib import Path

import yaml
from dotenv import load_dotenv

# Ensure project root is on sys.path so sibling packages are importable
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmark.connection import execute_dax, get_access_token, refresh_dataset
from benchmark.utils import RunResult, Timer, save_results, setup_logging

load_dotenv()
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Query execution
# ---------------------------------------------------------------------------

def run_dax_query(
    endpoint_id: str,
    endpoint_cfg: dict,
    query_id: str,
    dax: str,
    repetition: int,
    cache_mode: str,
    scale_factor: str,
    group_id: str,
    token: str,
    timeout_sec: int,
) -> RunResult:
    dataset_id = os.path.expandvars(endpoint_cfg["dataset_id"])

    with Timer() as t:
        rows, status = execute_dax(group_id, dataset_id, dax, token, timeout_sec)

    error_msg = status if status not in ("success", "timeout") else ""
    final_status = "error" if error_msg else status

    result = RunResult(
        endpoint=endpoint_id,
        scale_factor=scale_factor,
        query_id=query_id,
        cache_mode=cache_mode,
        repetition=repetition,
        elapsed_ms=round(t.elapsed_ms, 2),
        rows_returned=rows,
        status=final_status,
        error_message=error_msg,
    )
    logger.info(
        "[%s] %s | %s | %-4s | rep=%d | %.0f ms | rows=%d | %s",
        scale_factor, endpoint_id, query_id, cache_mode,
        repetition, result.elapsed_ms, rows, final_status,
    )
    return result


# ---------------------------------------------------------------------------
# Main benchmark loop
# ---------------------------------------------------------------------------

def run_benchmark(
    config: dict,
    scale_factors: list[str],
    dry_run: bool,
    endpoints_filter: list[str] | None = None,
    refresh: bool = False,
) -> list[RunResult]:
    group_id = os.path.expandvars(config["powerbi_group_id"])

    endpoints = config["endpoints"]
    if endpoints_filter:
        unknown = set(endpoints_filter) - set(endpoints)
        if unknown:
            logger.warning("Unknown endpoint(s) in --endpoints filter: %s", ", ".join(sorted(unknown)))
        endpoints = {k: v for k, v in endpoints.items() if k in endpoints_filter}
        if not endpoints:
            logger.error("No matching endpoints after applying --endpoints filter: %s", endpoints_filter)
            return []

    query_files = config["queries"]
    warm_reps = config.get("warm_repetitions", 3)
    timeout_sec = config.get("query_timeout_sec", 600)
    results_dir = config.get("results_dir", "results")

    # Load DAX query text once
    queries: dict[str, str] = {}
    for qid, path in query_files.items():
        queries[qid] = Path(path).read_text(encoding="utf-8")

    # Obtain token once (valid ~1 h) unless dry-run
    token = get_access_token() if not dry_run else "dry-run-token"

    all_results: list[RunResult] = []

    for sf in scale_factors:
        logger.info("=" * 60)
        logger.info("Starting scale factor block: %s", sf)
        logger.info("=" * 60)

        # --- Optional refresh to guarantee true cold state ---
        if refresh:
            logger.info("Refreshing %d endpoint dataset(s) to force cold state...", len(endpoints))
            for ep_id, ep_cfg in endpoints.items():
                if dry_run:
                    logger.info("[DRY-RUN] refresh | %s | %s", sf, ep_id)
                    continue
                dataset_id = os.path.expandvars(ep_cfg["dataset_id"])
                logger.info("  Refreshing %s ...", ep_id)
                status = refresh_dataset(group_id, dataset_id, token, ep_id)
                if status != "Completed":
                    raise RuntimeError(
                        f"Refresh of '{ep_id}' ended with status={status}"
                    )
                logger.info("  Refresh completed for %s.", ep_id)

        # --- Cold block (1 pass each, MEASURED, cache_mode="cold", rep=0) ---
        logger.info("Cold block (%s) — measuring first execution per (endpoint, query)...", sf)
        for ep_id, ep_cfg in endpoints.items():
            for qid, dax in queries.items():
                if dry_run:
                    logger.info("[DRY-RUN] cold | %s | %s | %s | rep=0", sf, ep_id, qid)
                    continue
                result = run_dax_query(
                    ep_id, ep_cfg, qid, dax,
                    repetition=0, cache_mode="cold",
                    scale_factor=sf, group_id=group_id,
                    token=token, timeout_sec=timeout_sec,
                )
                all_results.append(result)

        # --- Warm block (N repetitions each, MEASURED, cache_mode="warm") ---
        logger.info("Warm block (%s, %d reps)...", sf, warm_reps)
        for rep in range(1, warm_reps + 1):
            for ep_id, ep_cfg in endpoints.items():
                for qid, dax in queries.items():
                    if dry_run:
                        logger.info("[DRY-RUN] warm | %s | %s | %s | rep=%d", sf, ep_id, qid, rep)
                        continue
                    result = run_dax_query(
                        ep_id, ep_cfg, qid, dax,
                        repetition=rep, cache_mode="warm",
                        scale_factor=sf, group_id=group_id,
                        token=token, timeout_sec=timeout_sec,
                    )
                    all_results.append(result)

        logger.info("Scale factor %s complete.", sf)

    if all_results:
        csv_path, json_path = save_results(all_results, results_dir)
        logger.info("Results saved to: %s", csv_path)
        logger.info("Results saved to: %s", json_path)

    return all_results


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    setup_logging()

    parser = argparse.ArgumentParser(
        description="TPC-DS Direct Lake DAX benchmark runner."
    )
    parser.add_argument(
        "--config",
        default="benchmark/config.yaml",
        help="Path to config.yaml (default: benchmark/config.yaml)",
    )
    parser.add_argument(
        "--sf",
        nargs="+",
        default=None,
        help="Scale factors to run (e.g. --sf SF100). Defaults to all in config.",
    )
    parser.add_argument(
        "--endpoints",
        nargs="+",
        default=None,
        metavar="ENDPOINT_ID",
        help=(
            "Run only these endpoint IDs (e.g. --endpoints dl_warehouse dl_lakehouse_default). "
            "Defaults to all endpoints in config.yaml."
        ),
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help=(
            "Refresh every endpoint dataset before the cold block to guarantee a "
            "true cold cache state. Adds several minutes to the run."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be executed without actually running queries.",
    )
    args = parser.parse_args()

    with open(args.config, encoding="utf-8") as f:
        config = yaml.safe_load(f)

    scale_factors = args.sf or config.get("scale_factors", [])
    if not scale_factors:
        logger.error("No scale factors specified. Use --sf or set scale_factors in config.yaml.")
        sys.exit(1)

    run_benchmark(
        config,
        scale_factors,
        dry_run=args.dry_run,
        endpoints_filter=args.endpoints,
        refresh=args.refresh,
    )


if __name__ == "__main__":
    main()

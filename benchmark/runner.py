"""
benchmark/runner.py
Main TPC-DS benchmark runner for Fabric Direct Lake semantic models.

Execution order per scale-factor block:
  1. Warmup block: run all (endpoint × query) once — NOT timed, NOT saved.
     This primes the Direct Lake cache on an already-active capacity.
  2. Warm block: run all (endpoint × query) N times — TIMED, saved to results.

The Fabric capacity is assumed to be always active. No pause/resume is performed.

Usage:
    py benchmark/runner.py [--config benchmark/config.yaml] [--sf SF10 SF100]
                           [--endpoints dl_warehouse_frag dl_lakehouse_frag]
                           [--dry-run]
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

from benchmark.connection import execute_dax, get_access_token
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
        cache_mode="warm",
        repetition=repetition,
        elapsed_ms=round(t.elapsed_ms, 2),
        rows_returned=rows,
        status=final_status,
        error_message=error_msg,
    )
    logger.info(
        "[%s] %s | %s | rep=%d | %.0f ms | rows=%d | %s",
        scale_factor, endpoint_id, query_id,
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

        # --- Warmup block (1 pass each, NOT measured, NOT saved) ---
        logger.info("Warmup block (%s) — priming Direct Lake cache, not measuring...", sf)
        for ep_id, ep_cfg in endpoints.items():
            for qid, dax in queries.items():
                if dry_run:
                    logger.info("[DRY-RUN] warmup | %s | %s | %s", sf, ep_id, qid)
                    continue
                dataset_id = os.path.expandvars(ep_cfg["dataset_id"])
                with Timer() as t:
                    _, status = execute_dax(group_id, dataset_id, dax, token, timeout_sec)
                logger.debug("warmup | %s | %s | %s | %.0f ms | %s", sf, ep_id, qid, t.elapsed_ms, status)

        # --- Warm block (N repetitions each, MEASURED) ---
        logger.info("Warm block (%s, %d reps)...", sf, warm_reps)
        for rep in range(1, warm_reps + 1):
            for ep_id, ep_cfg in endpoints.items():
                for qid, dax in queries.items():
                    if dry_run:
                        logger.info("[DRY-RUN] warm | %s | %s | %s | rep=%d", sf, ep_id, qid, rep)
                        continue
                    result = run_dax_query(
                        ep_id, ep_cfg, qid, dax, rep, sf, group_id, token, timeout_sec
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
    )


if __name__ == "__main__":
    main()

"""Export Lakehouse compliance snapshot for benchmark schemas.

Writes:
  - results/lakehouse_compliance_latest.csv
  - results/lakehouse_compliance_latest.json
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Dict, Tuple

import pandas as pd
import requests
from dotenv import load_dotenv

DFS_BASE = "https://onelake.dfs.fabric.microsoft.com"
RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"

EXPECTED: Dict[str, Dict[str, bool]] = {
    "benchmark_default": {
        "expected_vorder_enabled": False,
        "expected_partitioned_by_ss_sold_date_sk": False,
    },
    "benchmark_partitioned": {
        "expected_vorder_enabled": False,
        "expected_partitioned_by_ss_sold_date_sk": True,
    },
    "benchmark_vorder": {
        "expected_vorder_enabled": True,
        "expected_partitioned_by_ss_sold_date_sk": False,
    },
}


def _get_storage_token() -> str:
    env_token = os.getenv("STORAGE_TOKEN")
    if env_token:
        return env_token

    az_exe = shutil.which("az")
    if az_exe is None:
        candidates = [
            r"C:\Program Files\Microsoft SDKs\Azure\CLI2\wbin\az.cmd",
            r"C:\Program Files (x86)\Microsoft SDKs\Azure\CLI2\wbin\az.cmd",
        ]
        az_exe = next((p for p in candidates if Path(p).exists()), None)

    if az_exe is None:
        raise RuntimeError(
            "Azure CLI not found. Install Azure CLI or set STORAGE_TOKEN env var."
        )

    cmd = [
        az_exe,
        "account",
        "get-access-token",
        "--resource",
        "https://storage.azure.com/",
        "--query",
        "accessToken",
        "-o",
        "tsv",
    ]
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode != 0:
        err = (out.stderr or out.stdout or "").strip()
        raise RuntimeError(f"Cannot get storage token via az: {err}")
    return out.stdout.strip()


def _dfs_list(ws_id: str, lh_id: str, directory: str, token: str) -> list[str]:
    url = f"{DFS_BASE}/{ws_id}"
    headers = {"Authorization": f"Bearer {token}", "x-ms-version": "2023-01-03"}
    params = {
        "resource": "filesystem",
        "recursive": "false",
        "directory": f"{lh_id}/{directory}",
    }

    names: list[str] = []
    continuation = None
    while True:
        if continuation:
            params["continuation"] = continuation
        resp = requests.get(url, headers=headers, params=params, timeout=60)
        resp.raise_for_status()
        for p in resp.json().get("paths", []):
            name = p.get("name", "")
            prefix = f"{lh_id}/"
            if name.startswith(prefix):
                name = name[len(prefix) :]
            names.append(name)
        continuation = resp.headers.get("x-ms-continuation")
        if not continuation:
            break

    return names


def _read_delta_configuration(
    ws_id: str, lh_id: str, schema_name: str, token: str
) -> Tuple[dict, str | None]:
    headers = {"Authorization": f"Bearer {token}", "x-ms-version": "2023-01-03"}
    table_dir = f"Tables/{schema_name}/store_sales"
    log_dir = f"{table_dir}/_delta_log"
    candidates = ["00000000000000000000.json"]

    list_url = f"{DFS_BASE}/{ws_id}"
    params = {
        "resource": "filesystem",
        "recursive": "false",
        "directory": f"{lh_id}/{log_dir}",
    }
    lr = requests.get(list_url, headers=headers, params=params, timeout=60)
    if lr.status_code == 200:
        paths = lr.json().get("paths", [])
        json_files = sorted(
            [
                p["name"].split("/")[-1]
                for p in paths
                if p.get("isDirectory") != "true"
                and p.get("name", "").endswith(".json")
            ]
        )
        for jf in json_files:
            if jf not in candidates:
                candidates.append(jf)

    for source in candidates:
        file_url = f"{DFS_BASE}/{ws_id}/{lh_id}/{log_dir}/{source}"
        r = requests.get(file_url, headers=headers, timeout=60)
        if r.status_code != 200:
            continue
        for line in r.text.splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            md = obj.get("metaData")
            if md:
                return md.get("configuration") or {}, source

    return {}, None


def main() -> int:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    ws_id = os.getenv("DATA_WORKSPACE_ID")
    lh_id = os.getenv("FABRIC_LAKEHOUSE_ID")
    if not ws_id or not lh_id:
        raise RuntimeError(
            "Missing DATA_WORKSPACE_ID or FABRIC_LAKEHOUSE_ID in environment/.env."
        )

    token = _get_storage_token()
    rows = []
    for schema, req in EXPECTED.items():
        try:
            cfg, source = _read_delta_configuration(ws_id, lh_id, schema, token)
            names = _dfs_list(ws_id, lh_id, f"Tables/{schema}/store_sales", token)
            actual_vorder = str(cfg.get("delta.parquet.vorder.enabled", "")).lower() == "true"
            actual_partition_layout = any("ss_sold_date_sk=" in n for n in names)
            check_vorder = actual_vorder == req["expected_vorder_enabled"]
            check_partition = (
                actual_partition_layout
                == req["expected_partitioned_by_ss_sold_date_sk"]
            )
            rows.append(
                {
                    "schema": schema,
                    "delta_log_source": source,
                    "vorder_property_raw": cfg.get("delta.parquet.vorder.enabled"),
                    "actual_vorder_enabled": actual_vorder,
                    "expected_vorder_enabled": req["expected_vorder_enabled"],
                    "check_vorder": check_vorder,
                    "actual_partition_layout_ss_sold_date_sk": actual_partition_layout,
                    "expected_partition_layout_ss_sold_date_sk": req[
                        "expected_partitioned_by_ss_sold_date_sk"
                    ],
                    "check_partition_layout": check_partition,
                    "compliant": check_vorder and check_partition,
                }
            )
        except Exception as ex:
            rows.append(
                {
                    "schema": schema,
                    "delta_log_source": None,
                    "vorder_property_raw": None,
                    "actual_vorder_enabled": None,
                    "expected_vorder_enabled": req["expected_vorder_enabled"],
                    "check_vorder": False,
                    "actual_partition_layout_ss_sold_date_sk": None,
                    "expected_partition_layout_ss_sold_date_sk": req[
                        "expected_partitioned_by_ss_sold_date_sk"
                    ],
                    "check_partition_layout": False,
                    "compliant": False,
                    "error": str(ex),
                }
            )

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows)
    csv_path = RESULTS_DIR / "lakehouse_compliance_latest.csv"
    json_path = RESULTS_DIR / "lakehouse_compliance_latest.json"
    df.to_csv(csv_path, index=False, encoding="utf-8")
    df.to_json(json_path, orient="records", force_ascii=False, indent=2)
    print(f"Saved: {csv_path}")
    print(f"Saved: {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


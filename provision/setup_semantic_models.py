"""
provision/setup_semantic_models.py
Provisions six Direct Lake semantic models (one per benchmark scenario)
in the SM workspace via the Fabric Items REST API.

Each model uses the shared TMDL templates in tmdl/, parametrised for its
schema name and data source function (Lakehouse vs Warehouse).
The M expression embeds the Lakehouse/Warehouse artifact ID explicitly for
cross-workspace Direct Lake binding.

Prerequisites:
  - az login (Fabric Contributor on SM workspace; access to data workspace)
  - .env populated with SM_WORKSPACE_ID, FABRIC_LAKEHOUSE_ID, FABRIC_WAREHOUSE_ID

After running, copy the printed item IDs into .env as SM_DL_*_ID variables.

Run:
    py provision/setup_semantic_models.py [--dry-run]
"""

import argparse
import base64
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

FABRIC_API = "https://api.fabric.microsoft.com/v1"
_AZ_CMD = "az.cmd" if sys.platform == "win32" else "az"

# ---------------------------------------------------------------------------
# Six benchmark endpoints to provision
# ---------------------------------------------------------------------------
ENDPOINTS = [
    {
        "id": "dl_lakehouse_default",
        "display_name": "SM_DL_LH_Default",
        "schema_name": "benchmark_default",
        "source_type": "lakehouse",
        "env_key": "SM_DL_LH_DEFAULT_ID",
    },
    {
        "id": "dl_lakehouse_partitioned",
        "display_name": "SM_DL_LH_Partitioned",
        "schema_name": "benchmark_partitioned",
        "source_type": "lakehouse",
        "env_key": "SM_DL_LH_PARTITIONED_ID",
    },
    {
        "id": "dl_lakehouse_vorder",
        "display_name": "SM_DL_LH_VOrder",
        "schema_name": "benchmark_vorder",
        "source_type": "lakehouse",
        "env_key": "SM_DL_LH_VORDER_ID",
    },
    {
        "id": "dl_warehouse",
        "display_name": "SM_DL_WH",
        "schema_name": "benchmark",
        "source_type": "warehouse",
        "env_key": "SM_DL_WH_ID",
    },
    {
        "id": "dl_lakehouse_frag",
        "display_name": "SM_DL_LH_Frag",
        "schema_name": "benchmark_frag",
        "source_type": "lakehouse",
        "env_key": "SM_DL_LH_FRAG_ID",
    },
    {
        "id": "dl_warehouse_frag",
        "display_name": "SM_DL_WH_Frag",
        "schema_name": "benchmark_frag",
        "source_type": "warehouse",
        "env_key": "SM_DL_WH_FRAG_ID",
    },
]


def _az_token() -> str:
    """Obtain a Fabric API bearer token via az CLI."""
    result = subprocess.run(
        [_AZ_CMD, "account", "get-access-token",
         "--resource", "https://analysis.windows.net/powerbi/api",
         "--output", "json"],
        capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout)["accessToken"]


def _load_tmdl_templates(tmdl_dir: Path) -> dict[str, str]:
    """
    Load all TMDL template files from tmdl/.
    Returns {api_definition_path: raw_content}.
    """
    templates: dict[str, str] = {}
    templates["definition/model.tmdl"] = (tmdl_dir / "model.tmdl").read_text(encoding="utf-8")
    for tbl_file in sorted((tmdl_dir / "tables").glob("*.tmdl")):
        templates[f"definition/tables/{tbl_file.name}"] = tbl_file.read_text(encoding="utf-8")
    return templates


def _parametrize(content: str, schema_name: str, datasource_fn: str) -> str:
    """Replace TMDL placeholders with the endpoint-specific values."""
    return (
        content
        .replace("{SCHEMA_NAME}", schema_name)
        .replace("{DATASOURCE_FUNCTION}", datasource_fn)
    )


def _build_parts(templates: dict[str, str], schema_name: str, datasource_fn: str) -> list[dict]:
    """Render templates and encode each as base64 for the Fabric Items API."""
    parts = []
    for path, content in templates.items():
        rendered = _parametrize(content, schema_name, datasource_fn)
        parts.append({
            "path": path,
            "payload": base64.b64encode(rendered.encode("utf-8")).decode("ascii"),
            "payloadType": "InlineBase64",
        })
    return parts


def _create_model(
    workspace_id: str,
    display_name: str,
    parts: list[dict],
    token: str,
) -> str:
    """POST to Fabric Items API to create the semantic model. Returns the item ID."""
    url = f"{FABRIC_API}/workspaces/{workspace_id}/semanticModels"
    body = {
        "displayName": display_name,
        "definition": {"parts": parts},
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    resp = requests.post(url, json=body, headers=headers, timeout=120)
    if not resp.ok:
        raise RuntimeError(
            f"Failed to create '{display_name}': {resp.status_code} {resp.text[:500]}"
        )
    return resp.json()["id"]


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(levelname)-8s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    parser = argparse.ArgumentParser(
        description="Provision Direct Lake semantic models in a Fabric workspace."
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Log what would be created without calling the Fabric API.",
    )
    args = parser.parse_args()

    workspace_id = os.environ["SM_WORKSPACE_ID"]
    data_workspace_id = os.environ["DATA_WORKSPACE_ID"]
    lakehouse_id = os.environ["FABRIC_LAKEHOUSE_ID"]
    warehouse_id = os.environ["FABRIC_WAREHOUSE_ID"]
    tmdl_dir = Path(__file__).resolve().parents[1] / "tmdl"

    logger.info("Loading TMDL templates from %s ...", tmdl_dir)
    templates = _load_tmdl_templates(tmdl_dir)
    logger.info("Loaded %d template parts.", len(templates))

    token = _az_token() if not args.dry_run else "dry-run-placeholder"

    provisioned: list[tuple[str, str]] = []

    for ep in ENDPOINTS:
        artifact_id = lakehouse_id if ep["source_type"] == "lakehouse" else warehouse_id
        datasource_fn = (
            f'AzureStorage.DataLake('
            f'"https://onelake.dfs.fabric.microsoft.com/{data_workspace_id}/{artifact_id}", '
            f'[HierarchicalNavigation=true])'
        )
        logger.info(
            "Provisioning %s  (schema=%s, source=%s)",
            ep["display_name"], ep["schema_name"], ep["source_type"],
        )
        parts = _build_parts(templates, ep["schema_name"], datasource_fn)

        if args.dry_run:
            logger.info("  [DRY-RUN] %d parts ready — skipping API call.", len(parts))
            provisioned.append((ep["env_key"], "<dry-run>"))
            continue

        item_id = _create_model(workspace_id, ep["display_name"], parts, token)
        logger.info("  Created: id=%s", item_id)
        provisioned.append((ep["env_key"], item_id))

    print()
    print("─" * 60)
    print("Add these lines to your .env file:")
    print("─" * 60)
    for key, val in provisioned:
        print(f"{key}={val}")


if __name__ == "__main__":
    main()

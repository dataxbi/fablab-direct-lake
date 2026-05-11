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
POWERBI_API = "https://api.powerbi.com/v1.0/myorg"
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
    templates["definition.pbism"] = (tmdl_dir / "definition.pbism").read_text(encoding="utf-8")
    templates["definition/database.tmdl"] = (tmdl_dir / "database.tmdl").read_text(encoding="utf-8")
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


def _strip_comments(content: str) -> str:
    """Remove // comments and lineageTag properties (auto-generated; not accepted by Fabric API)."""
    lines = []
    for ln in content.splitlines():
        stripped = ln.strip()
        if stripped.startswith("//") or stripped.startswith("lineageTag:"):
            continue
        lines.append(ln)
    return "\n".join(lines)


def _build_parts(templates: dict[str, str], schema_name: str, datasource_fn: str) -> list[dict]:
    """Render templates and encode each as base64 for the Fabric Items API."""
    parts = []
    for path, content in templates.items():
        rendered = _parametrize(content, schema_name, datasource_fn)
        if path.endswith(".tmdl"):
            rendered = _strip_comments(rendered)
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
    import time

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

    # 201 Synchronous: item is in the response body
    if resp.status_code == 201:
        data = resp.json()
        if data and "id" in data:
            return data["id"]

    # 202 Asynchronous: poll the Location URL until the operation completes
    if resp.status_code == 202:
        location = resp.headers.get("Location")
        if not location:
            raise RuntimeError(
                f"202 response for '{display_name}' but no Location header."
            )
        logger.info("  Operation accepted (202), polling %s ...", location)
        for attempt in range(30):
            time.sleep(4)
            poll = requests.get(location, headers=headers, timeout=30)
            if not poll.ok:
                raise RuntimeError(
                    f"Polling failed for '{display_name}': {poll.status_code} {poll.text[:300]}"
                )
            try:
                data = poll.json()
            except Exception:
                data = None
            logger.debug("  Poll attempt %d: %s", attempt + 1, str(data)[:200])
            if isinstance(data, dict):
                status = data.get("status", "")
                if status == "Succeeded":
                    # ID can be in data["result"]["itemId"] or data["itemId"] or data["id"]
                    item_id = (
                        (data.get("result") or {}).get("itemId")
                        or (data.get("result") or {}).get("id")
                        or data.get("itemId")
                        or data.get("id")
                    )
                    if item_id:
                        return item_id
                    # Fabric sometimes returns no ID in the LRO body — list and match by name
                    logger.info("  ID not in LRO response; looking up by display name ...")
                    list_resp = requests.get(
                        f"{FABRIC_API}/workspaces/{workspace_id}/semanticModels",
                        headers=headers,
                        timeout=30,
                    )
                    if list_resp.ok:
                        for item in list_resp.json().get("value", []):
                            if item.get("displayName") == display_name:
                                return item["id"]
                    raise RuntimeError(
                        f"Operation succeeded for '{display_name}' but could not find item ID."
                    )
                if status == "Failed":
                    raise RuntimeError(
                        f"Operation failed for '{display_name}': {data}"
                    )
        raise RuntimeError(f"Timed out waiting for '{display_name}' to be created.")

    raise RuntimeError(
        f"Unexpected status {resp.status_code} for '{display_name}': {resp.text[:300]}"
    )


def _refresh_dataset(
    workspace_id: str,
    dataset_id: str,
    display_name: str,
    token: str,
    timeout_sec: int = 600,
    poll_interval_sec: int = 10,
) -> str:
    """
    Trigger a Power BI dataset refresh and poll until it completes.
    Returns the final refresh status ("Completed", "Failed", "Disabled", etc.).
    Raises RuntimeError on HTTP/API errors (not on a "Failed" refresh status).
    """
    import time

    base = f"{POWERBI_API}/groups/{workspace_id}/datasets/{dataset_id}/refreshes"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    body = {"notifyOption": "NoNotification"}

    resp = requests.post(base, json=body, headers=headers, timeout=60)
    if resp.status_code not in (200, 202):
        raise RuntimeError(
            f"Refresh request failed for '{display_name}': "
            f"{resp.status_code} {resp.text[:300]}"
        )

    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        time.sleep(poll_interval_sec)
        poll = requests.get(f"{base}?$top=1", headers=headers, timeout=30)
        if not poll.ok:
            raise RuntimeError(
                f"Refresh polling failed for '{display_name}': "
                f"{poll.status_code} {poll.text[:300]}"
            )
        items = poll.json().get("value", [])
        if not items:
            continue
        status = items[0].get("status", "Unknown")
        if status != "Unknown" and status != "InProgress":
            return status
        logger.info("  Refresh in progress for '%s' ...", display_name)

    raise RuntimeError(
        f"Timed out waiting for refresh of '{display_name}' after {timeout_sec}s."
    )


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
    parser.add_argument(
        "--no-refresh", action="store_true",
        help="Skip the Direct Lake refresh after each model is created.",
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

        if args.no_refresh:
            continue

        # dl_lakehouse_frag is known to fail refresh (too many Parquet files).
        # Treat its refresh failure as a warning; everything else is fatal.
        allow_refresh_failure = ep["id"] == "dl_lakehouse_frag"
        try:
            logger.info("  Refreshing %s ...", ep["display_name"])
            status = _refresh_dataset(workspace_id, item_id, ep["display_name"], token)
            if status == "Completed":
                logger.info("  Refresh completed for %s.", ep["display_name"])
            elif allow_refresh_failure:
                logger.warning(
                    "  Refresh status=%s for %s (excluded from benchmark — ignoring).",
                    status, ep["display_name"],
                )
            else:
                raise RuntimeError(
                    f"Refresh of '{ep['display_name']}' ended with status={status}"
                )
        except RuntimeError as exc:
            if allow_refresh_failure:
                logger.warning(
                    "  Refresh of %s failed (excluded from benchmark — ignoring): %s",
                    ep["display_name"], exc,
                )
            else:
                raise

    print()
    print("─" * 60)
    print("Add these lines to your .env file:")
    print("─" * 60)
    for key, val in provisioned:
        print(f"{key}={val}")


if __name__ == "__main__":
    main()

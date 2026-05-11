"""
benchmark/connection.py
Power BI REST API connection for executing DAX queries against Direct Lake
semantic models via the executeQueries endpoint.

Authentication uses an Azure access token obtained from `az account get-access-token`
(resource: https://analysis.windows.net/powerbi/api). This avoids browser popups
and works with the az login session.
"""

import json
import logging
import os
import subprocess
import sys

import requests
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

POWERBI_API = "https://api.powerbi.com/v1.0/myorg"
_AZ_CMD = "az.cmd" if sys.platform == "win32" else "az"
_POWERBI_RESOURCE = "https://analysis.windows.net/powerbi/api"


def get_access_token() -> str:
    """Obtain a Power BI API bearer token via az CLI."""
    result = subprocess.run(
        [_AZ_CMD, "account", "get-access-token",
         "--resource", _POWERBI_RESOURCE,
         "--output", "json"],
        capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout)["accessToken"]


def execute_dax(
    group_id: str,
    dataset_id: str,
    dax_query: str,
    token: str,
    timeout_sec: int = 600,
) -> tuple[int, str]:
    """
    Execute a DAX EVALUATE query against a Power BI / Fabric semantic model.

    Returns:
        (rows_returned, status)
        status is "success", "timeout", or an error string.

    The Power BI executeQueries API returns JSON in the form:
        {"results": [{"tables": [{"rows": [...]}]}]}
    """
    url = f"{POWERBI_API}/groups/{group_id}/datasets/{dataset_id}/executeQueries"
    body = {
        "queries": [{"query": dax_query}],
        "serializerSettings": {"includeNulls": True},
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    try:
        resp = requests.post(url, json=body, headers=headers, timeout=timeout_sec)
    except requests.exceptions.Timeout:
        return 0, "timeout"

    if not resp.ok:
        return 0, f"error: {resp.status_code} {resp.text[:200]}"

    try:
        data = resp.json()
        rows = data["results"][0]["tables"][0].get("rows", [])
        return len(rows), "success"
    except (KeyError, IndexError, ValueError) as exc:
        return 0, f"error: malformed response — {exc}"

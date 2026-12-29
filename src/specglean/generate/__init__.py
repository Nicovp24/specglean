import json

from specglean.generate.client import to_client
from specglean.generate.mcp_server import to_mcp_server
from specglean.generate.openapi import to_openapi
from specglean.infer.model import Api


def render_all(api: Api) -> dict[str, str]:
    """Every generated file by name."""
    return {
        "openapi.json": json.dumps(to_openapi(api), indent=2) + "\n",
        "client.py": to_client(api),
        "server.py": to_mcp_server(api),
    }


__all__ = ["render_all", "to_client", "to_mcp_server", "to_openapi"]

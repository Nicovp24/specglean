"""Run the shop (default) or write its reference specification with ``--export``."""

import argparse
import json
from pathlib import Path
from typing import Any

import uvicorn

from examples.shop.app import create_app

SPEC_PATH = Path(__file__).parent / "openapi.json"


def reference_spec() -> dict[str, Any]:
    return create_app().openapi()


def render_spec() -> str:
    return json.dumps(reference_spec(), indent=2, sort_keys=True) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m examples.shop", description=__doc__)
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument("--export", action="store_true", help="write openapi.json and exit")
    arguments = parser.parse_args()
    if arguments.export:
        SPEC_PATH.write_text(render_spec(), encoding="utf-8", newline="\n")
        return
    uvicorn.run(create_app(), host="127.0.0.1", port=arguments.port)


if __name__ == "__main__":
    main()

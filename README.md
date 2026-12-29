# specglean

Infer an OpenAPI spec, a typed client and an MCP server from the requests a website makes.

Work in progress. Today it records and redacts traffic; specification and code generation come next.

## Try it

Requires Python 3.12 or later and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run playwright install chromium
uv run python -m examples.shop            # a fictional shop on http://127.0.0.1:8100
```

In another terminal:

```bash
uv run specglean capture http://127.0.0.1:8100/ http://127.0.0.1:8100/product/7
uv run specglean show
```

With `--headed` you drive the browser yourself, under the same limits.

## Limits

- Only the hosts of the given URLs are contacted. Use `--allow-host` to add more, such as a CDN.
- Only `GET`, `HEAD` and `OPTIONS` are sent. Other methods are blocked and noted as observed.
- robots.txt applies to every request, including the ones made by scripts.
- The session stops if a page answers 401, 403, 407, 429 or 503, or an API call answers 429. There is no
  evasion of any kind.
- Values are replaced by their type, format and a keyed hash before they are stored.

Design decisions are in [docs/adr](docs/adr).

## Development

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv run pytest -n 4
```

## License

MIT

# specglean

[![CI](https://github.com/Nicovp24/specglean/actions/workflows/ci.yml/badge.svg)](https://github.com/Nicovp24/specglean/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776ab)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-0b6e6a)](LICENSE)

**Point it at a website. Get its API.** specglean explores a site in a real browser, reads the
requests its pages make and writes an OpenAPI document, a typed Python client and an MCP server.

It runs on your computer, needs no AI model and only reads.

![The browser explores a shop on the left while its API routes are written down on the right](docs/images/demo.gif)

[Quick start](#quick-start) |
[What you get](#what-you-get) |
[How it works](#how-it-works) |
[Safety](#limits-it-respects) |
[Benchmark](#benchmark) |
[Limitations](#limitations) |
[Similar projects](#similar-projects)

## The problem

Many sites have a JSON API that only their own front end uses, with no documentation. To work with
one, you open the network tab, copy requests, guess which parts of the address are parameters and
write types by hand from a few examples.

specglean does that work, and shows you each route as it finds it.

Use it on sites that you own or are allowed to explore. An API found this way is not a public
contract: the site's terms still apply, and it can change at any time.

## Quick start

You need Python 3.12 or later, [uv](https://docs.astral.sh/uv/) and Node 24 to build the interface.

```bash
git clone https://github.com/Nicovp24/specglean.git
cd specglean
uv sync
uv run playwright install chromium
cd web && npm ci && npm run build && cd ..
```

The repository includes a fictional shop to try it on. Start it in one terminal:

```bash
uv run python -m examples.shop
```

Open the interface in another, enter `http://127.0.0.1:8100/` and press Explore:

```bash
uv run specglean ui
```

![Start screen with the address, the three explorers and an example of the result](docs/images/start.png)

### From the terminal

```bash
uv run specglean explore http://127.0.0.1:8100/
uv run specglean generate --out shop_api
```

| Command | What it does |
|---|---|
| `specglean ui` | Shows the exploration live and lets you download the result |
| `specglean explore URL` | Explores a site on its own |
| `specglean capture URL --headed` | Lets you drive the browser yourself, under the same limits |
| `specglean show` | Summarises a captured session |
| `specglean generate` | Writes the three files from a session |

## What you get

| File | Contents |
|---|---|
| `openapi.json` | OpenAPI 3.1 document with routes, parameters and response schemas |
| `client.py` | Sync and async clients with Pydantic models |
| `server.py` | MCP server that offers the same endpoints as read-only tools |

This is what it writes for the example shop, without having seen its source code:

```python
class Product(_Model):
    id: int
    name: str
    category: str
    price: float
    in_stock: bool
    discount_percent: int | None


class ProductPage(_Model):
    items: list[Product]
    page: int
    page_size: int
    total: int
```

And this is how you use it, from inside `shop_api/`:

```python
from client import Client

with Client() as client:
    page = client.list_products(category="desks")
    print(page.items[0].name, page.items[0].price)
```

To give the same API to an assistant that speaks MCP, run `uv run python shop_api/server.py`. It
communicates over stdio.

![The generated client in the interface, next to the list of endpoints](docs/images/client.png)

## How it works

```mermaid
flowchart LR
  E[Explorer] -->|harmless action| B[Chromium]
  M[Heuristic or model] -->|picks one| E
  B <-->|every request| P[Policy]
  B -->|traffic| R[Redactor]
  R --> D[(SQLite)]
  D --> I[Route grouping and schema inference]
  I --> A[API model]
  A --> O[openapi.json]
  A --> C[client.py]
  A --> S[server.py]
  A -.->|live| U[Interface]
```

1. **Explore.** Code lists what can be done on the page and drops anything that could change data.
2. **Filter.** Every request of the browser, including workers and popups, passes the policy.
3. **Redact.** Values become types, formats and keyed hashes before they are stored.
4. **Infer.** `/products/1` and `/products/2` become `/products/{product_id}`, and their responses
   merge into one schema.
5. **Generate.** The three files come from the same API model, so they agree with each other.

The code decides and a model can only assist. The reasons are written down in four short records:

1. [Deterministic core](docs/adr/0001-deterministic-core.md)
2. [Store shapes, not values](docs/adr/0002-redact-by-default.md)
3. [Enforce the policy on the whole browser](docs/adr/0003-browser-wide-gate.md)
4. [The model picks a number from a list](docs/adr/0004-model-picks-from-a-list.md)

Built with Playwright, FastAPI, Pydantic, SQLite and the MCP SDK. The interface uses Angular.

### Exploring with a model

The default explorer follows fixed rules. A model can choose the order of the actions instead, and
suggest better names. It picks from the same list and has the same step limit, so it does not
search deeper: it can only spend the steps better.

| Explorer | Runs | Needs |
|---|---|---|
| `heuristic` (default) | In specglean itself | Nothing |
| `ollama` | On your computer | [Ollama](https://ollama.com) and `qwen3.5:9b`, about 6 GB of video memory |
| `gemini` | At Google | `GEMINI_API_KEY` in `.env` |

```bash
uv run specglean explore URL --agent ollama
uv run specglean generate --names-from ollama
```

Settings are listed in [.env.example](.env.example). Google may use requests made on the free tier
of Gemini to improve its products. Models receive page labels and route templates, never responses.

## Limits it respects

- Only the hosts you name are contacted. Use `--allow-host` to add more, such as a CDN.
- Only `GET`, `HEAD` and `OPTIONS` are sent. Other methods are blocked and documented as observed.
- Controls that look like buying, deleting, sending or signing in are never used.
- robots.txt applies to every request, including the ones made by scripts.
- Pages, steps, requests, time and pace are bounded.
- The session stops when the site refuses or throttles it. Logins, captchas and bot protection are
  not bypassed, and the browser identifies itself.
- Values are replaced by their type, format and a keyed hash before they are stored.
- The interface listens on localhost and requires a token.

## Benchmark

Each explorer starts at the home page of a site whose API is known. "Correct fields" is the share of
response fields, among the endpoints found, with exactly the reference types. Pending means that it
has not been run.

<!-- benchmark:start -->
| Site | Step limit | Explorer | Endpoints found | False positives | Correct fields | Time | Runs |
|---|---|---|---|---|---|---|---|
| shop | 15 | Heuristic | 11 of 11 | 0 | 96.4% | 13 s | 3 |
| shop | 15 | Ollama `qwen3.5:9b` | 11 of 11 | 0 | 96.4% | 70 s | 1 |
| shop | 15 | Gemini | pending | pending | pending | pending | 0 |
| shop | 40 | Heuristic | 11 of 11 | 0 | 100% | 21 s | 3 |
| shop | 40 | Ollama | pending | pending | pending | pending | 0 |
| shop | 40 | Gemini | pending | pending | pending | pending | 0 |
| transit | 15 | Heuristic | 9 of 10 | 0 | 96.4% | 11 s | 3 |
| transit | 15 | Ollama | pending | pending | pending | pending | 0 |
| transit | 15 | Gemini | pending | pending | pending | pending | 0 |
| transit | 40 | Heuristic | 9 of 10 | 0 | 93% | 19 s | 3 |
| transit | 40 | Ollama | pending | pending | pending | pending | 0 |
| transit | 40 | Gemini | pending | pending | pending | pending | 0 |

Median, with the range when runs differ. Measured at commit 53daf46, de5d6fd.
<!-- benchmark:end -->

How to read it:

- `shop` was used during development, so its results are optimistic.
- `transit` was written after the explorer was finished. The first run found 4 of 10 endpoints,
  because routes after a `#` were all taken for the same page. That bug was fixed, which means the
  site no longer counts as unseen. The original result is in
  [benchmark/results/history](benchmark/results/history).
- Both sites are small and were written by the author. They say little about large real sites.
- The Ollama row is a single run, too few to compare it with the heuristic. It was made before the
  shop was redesigned, on shorter pages, with a context of 8192 tokens. The series was stopped because the computer ran out of memory, and a retry with the
  current default of 4096 was stopped for the same reason. Gemini has not been run.
- Times were measured on a laptop with an NVIDIA RTX 4060 (8 GB) and up to 20 requests per second.
  The default pace is 2.

Raw results, including every step taken, are in [benchmark/results](benchmark/results). To repeat:

```bash
uv run python -m benchmark.run --agent heuristic --site shop --site transit --steps 15 --steps 40 --runs 3
uv run python -m benchmark.report
```

## Limitations

- Inference only knows what it saw. A field that is sometimes null looks non-nullable until a null
  appears, and nothing is marked as required after a single sample.
- Query parameters are never marked as required, because traffic cannot prove it. The OpenAPI
  document notes the ones that the site always sent.
- Maps whose keys look like names, such as `{"L1": [3, 9]}`, are described as objects with fixed
  fields.
- Forms with several text fields are not filled in, so the endpoints behind them are missed.
- POST endpoints, which includes most GraphQL APIs, are observed but never called. Their responses
  are unknown and the client leaves them out.
- WebSockets are blocked. Responses that are not JSON are ignored.
- Readable names in addresses (`/users/ana-example`) are stored, because they cannot be told apart
  from the API's own words.
- The generated client covers one origin, the one with the most endpoints.
- Networks that require a proxy are not supported.

## Similar projects

- [reverse-api-engineer](https://github.com/kalil0321/reverse-api-engineer) records a browsing
  session and has an AI coding agent write and check the client in the language you ask for. It is more flexible and handles cases these rules cannot. specglean does not
  need a model and gives the same output for the same traffic.
- [site2cli](https://github.com/lonexreb/site2cli) is the closest in output: OpenAPI 3.1, a Python
  client and MCP tools, plus a JavaScript client, command line tools and scraping features. specglean
  does less. It focuses on read-only exploration, on redacting before storing and on a live view.
- [mitmproxy2swagger](https://github.com/alufers/mitmproxy2swagger) converts traffic that you
  captured yourself, or a HAR file from the browser, into OpenAPI. It works with any client that can
  use a proxy, mobile apps included. It does not explore the site or generate code.

These notes come from each project's documentation in December 2026.

## Development

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv run pytest -n 4
cd web && npm test -- --watch=false
```

End-to-end tests start the example sites and a real Chromium. No test needs the network or a model.

| Folder | Contents |
|---|---|
| `src/specglean/policy` | Scope, methods, robots.txt, pace and budgets |
| `src/specglean/capture` | Browser control and redaction |
| `src/specglean/explore` | Safe actions and the strategies that choose one |
| `src/specglean/infer`, `generate` | From traffic to API model, and from there to files |
| `src/specglean/server`, `web` | Local server and Angular interface |
| `examples`, `benchmark` | Sites with a known API, and the measurements against them |

## License

[MIT](LICENSE)

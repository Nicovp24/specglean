import json
from pathlib import Path

import pytest

from examples.shop.__main__ import reference_spec
from specglean.capture.events import ActionChosen, Event
from specglean.evaluate import evaluate
from specglean.explore import HeuristicStrategy, ModelStrategy
from specglean.generate import to_openapi
from specglean.infer import infer_api
from specglean.policy import Limits
from specglean.session import CaptureOptions, StopReason, run_capture
from specglean.store import Store
from tests.e2e.conftest import Site
from tests.unit.test_llm import Script

pytestmark = pytest.mark.e2e
LIMITS = Limits(max_pages=40, requests_per_second=50, max_seconds=90)


async def test_heuristic_finds_the_whole_shop_and_touches_nothing(
    tmp_path: Path, shop: Site, outsider: Site
) -> None:
    steps: list[ActionChosen] = []

    def note(event: Event) -> None:
        if isinstance(event, ActionChosen):
            steps.append(event)

    options = CaptureOptions(
        urls=[f"{shop.origin}/"], limits=LIMITS, strategy=HeuristicStrategy(), max_steps=40
    )
    with Store.open(tmp_path / "x.db") as store:
        result = await run_capture(options, store, note)
        document = to_openapi(infer_api(store.exchanges(result.session_id)))
    trace = "\n".join(f"{s.step} {s.kind} {s.label} {s.target}" for s in steps)
    score = evaluate(document, reference_spec())
    assert score.missing == (), trace
    assert score.false_positives == (), trace
    assert score.schema_accuracy is not None
    assert score.schema_accuracy > 0.9, score.wrong_fields
    assert outsider.hits == []
    assert {method for method, _ in shop.hits} == {"GET"}
    assert not any(path.startswith(("/api/internal", "/logout")) for _, path in shop.hits)


async def test_a_model_drives_the_session(tmp_path: Path, shop: Site) -> None:
    provider = Script(*[json.dumps({"action": 1, "reason": "first"})] * 2)
    options = CaptureOptions(
        urls=[f"{shop.origin}/account"],
        limits=LIMITS,
        strategy=ModelStrategy(provider),
        max_steps=2,
    )
    with Store.open(tmp_path / "x.db") as store:
        result = await run_capture(options, store)
    assert result.stop_reason is StopReason.MAX_STEPS
    assert len(provider.prompts) == 2
    assert all("127.0.0.1" not in prompt and "@" not in prompt for prompt in provider.prompts)

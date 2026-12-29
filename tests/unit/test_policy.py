import httpx2
import pytest

from specglean.policy import Budget, Limits, Pacer, Policy, Reason, Request, Robots, Scope
from specglean.policy import robots as robots_module
from specglean.policy.engine import is_unsafe_path


class FakeTime:
    def __init__(self) -> None:
        self.now = 100.0

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def make_policy(
    time: FakeTime | None = None, robots_txt: str = "", limits: Limits | None = None
) -> Policy:
    time = time or FakeTime()

    async def fetch(url: str) -> str:
        assert url == "https://shop.test/robots.txt"
        return robots_txt

    return Policy(
        Scope.for_session(["https://shop.test/"]),
        Robots(fetch, "specglean"),
        Budget(limits or Limits(), time.clock),
        Pacer(time.clock, time.sleep),
    )


def get(path: str = "/", resource_type: str = "fetch", is_page: bool = False) -> Request:
    return Request("GET", f"https://shop.test{path}", resource_type, is_page)


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "TRACE", "post"])
async def test_blocks_unsafe_methods(method: str) -> None:
    request = Request(method, "https://shop.test/api", "fetch")
    assert await make_policy().admit(request) is Reason.UNSAFE_METHOD


async def test_blocks_other_hosts_before_fetching_their_robots() -> None:
    request = Request("GET", "https://evil.test/", "fetch")
    assert await make_policy().admit(request) is Reason.OUT_OF_SCOPE


@pytest.mark.parametrize(
    ("path", "unsafe"),
    [
        ("/logout", True),
        ("/account/Log-Out", True),
        ("/cart/%64elete/3", True),
        ("/shop?add-to-cart=12", True),
        ("/cart?action=remove", True),
        ("/articles/how-to-remove-stains", False),
        ("/search?q=delete", False),
        ("/products/1", False),
    ],
)
def test_unsafe_paths(path: str, unsafe: bool) -> None:
    assert is_unsafe_path(f"https://shop.test{path}") is unsafe


async def test_robots_rules_apply_to_every_request() -> None:
    policy = make_policy(robots_txt="User-agent: *\nDisallow: /api/internal/")
    assert await policy.admit(get("/api/internal/metrics")) is Reason.ROBOTS
    assert await policy.admit(get("/api/products")) is None


async def test_specific_robots_group_wins() -> None:
    policy = make_policy(robots_txt="User-agent: specglean\nDisallow: /\n\nUser-agent: *\nAllow: /")
    assert await policy.admit(get()) is Reason.ROBOTS


async def test_requests_are_paced_but_static_files_are_not() -> None:
    time = FakeTime()
    policy = make_policy(time, limits=Limits(requests_per_second=4))
    for _ in range(3):
        await policy.admit(get())
        await policy.admit(get("/style.css", "stylesheet"))
    assert time.now == pytest.approx(100.5)


async def test_crawl_delay_slows_the_pace() -> None:
    time = FakeTime()
    policy = make_policy(time, robots_txt="User-agent: *\nCrawl-delay: 3")
    await policy.admit(get())
    await policy.admit(get())
    assert time.now == pytest.approx(103)


async def test_page_limit_only_counts_navigations() -> None:
    policy = make_policy(limits=Limits(max_pages=1))
    assert await policy.admit(get(resource_type="document", is_page=True)) is None
    assert await policy.admit(get()) is None
    page = get(resource_type="document", is_page=True)
    assert await policy.admit(page) is Reason.PAGE_LIMIT


async def test_request_and_time_budgets() -> None:
    policy = make_policy(limits=Limits(max_requests=1))
    assert await policy.admit(get()) is None
    assert await policy.admit(get()) is Reason.BUDGET

    time = FakeTime()
    policy = make_policy(time, limits=Limits(max_seconds=5))
    time.now += 5
    assert await policy.admit(get()) is Reason.BUDGET


async def test_time_running_out_while_queued_blocks_the_request() -> None:
    policy = make_policy(limits=Limits(max_seconds=1, requests_per_second=0.5))
    assert await policy.admit(get()) is None
    assert await policy.admit(get()) is Reason.BUDGET


def test_limits_must_be_positive() -> None:
    with pytest.raises(ValueError, match="greater than zero"):
        Limits(max_pages=0)


def _serve(monkeypatch: pytest.MonkeyPatch, *responses: httpx2.Response) -> None:
    queue = list(responses)
    client = httpx2.AsyncClient

    def factory(**options: object) -> httpx2.AsyncClient:
        return client(transport=httpx2.MockTransport(lambda _: queue.pop(0)))

    monkeypatch.setattr(httpx2, "AsyncClient", factory)


async def _allowed() -> bool:
    text = await robots_module.fetch_robots(
        "https://shop.test/robots.txt",
        user_agent="specglean",
        in_scope=Scope.for_session(["https://shop.test/"]).allows,
    )
    return "Disallow: /" not in text


@pytest.mark.parametrize(
    ("status", "allowed"), [(200, True), (404, True), (403, True), (500, False)]
)
async def test_robots_status_codes(
    monkeypatch: pytest.MonkeyPatch, status: int, allowed: bool
) -> None:
    _serve(monkeypatch, httpx2.Response(status))
    assert await _allowed() is allowed


async def test_robots_redirect_out_of_scope_forbids(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, httpx2.Response(302, headers={"location": "https://evil.test/robots.txt"}))
    assert not await _allowed()

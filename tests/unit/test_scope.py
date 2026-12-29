import pytest

from specglean.policy import HostRule, Scope, ScopeError


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://shop.test/a", True),
        ("http://SHOP.test./a", True),
        ("https://shop.test:8443/", False),
        ("https://api.shop.test/", False),
        ("https://shop.test.evil.test/", False),
        ("https://shop.test@evil.test/", False),
        ("https://evil.test/?u=https://shop.test/", False),
        ("https://a.cdn.test/x.js", True),
        ("https://cdn.test/x.js", False),
        ("https://notcdn.test/x.js", False),
        ("ftp://shop.test/", False),
        ("https://shop.test:bad/", False),
        ("https://[broken/", False),
    ],
)
def test_allows(url: str, allowed: bool) -> None:
    scope = Scope.for_session(["https://shop.test/start"], ["*.cdn.test"])
    assert scope.allows(url) is allowed


def test_explicit_port_is_exact() -> None:
    scope = Scope.for_session(["http://127.0.0.1:8100/"])
    assert scope.allows("http://127.0.0.1:8100/x")
    assert not scope.allows("http://127.0.0.1:8101/x")
    assert not scope.allows("http://127.0.0.1/x")


@pytest.mark.parametrize(
    "text", ["", "*", "a b", "host:0", "host:x", "x , EXCLUDE evil.test", "https://shop.test"]
)
def test_rejects_malformed_hosts(text: str) -> None:
    with pytest.raises(ScopeError):
        HostRule.parse(text)


@pytest.mark.parametrize("url", ["shop.test", "file:///etc/passwd", "http://", "http://a:99999/"])
def test_rejects_malformed_urls(url: str) -> None:
    with pytest.raises(ScopeError):
        HostRule.from_url(url)


def test_resolver_flag_lists_every_host_once() -> None:
    scope = Scope.for_session(["http://a.test:1/", "http://a.test:2/"], ["*.b.test"])
    assert scope.resolver_flag() == (
        "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE a.test , EXCLUDE *.b.test"
    )

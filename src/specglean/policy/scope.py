"""Which origins a session may contact."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Self
from urllib.parse import SplitResult, urlsplit

DEFAULT_PORTS = {"http": 80, "https": 443}
_HOST = re.compile(r"(\*\.)?[a-z0-9_]([a-z0-9_.-]*[a-z0-9_])?")


class ScopeError(ValueError):
    """The user supplied a host or URL that cannot be turned into a scope rule."""


def _normalise_host(host: str) -> str:
    host = host.lower().rstrip(".")
    if not host.isascii():
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError as error:
            raise ScopeError(f"invalid host: {host!r}") from error
    # The host also ends up in a Chromium flag, so anything unusual is rejected here.
    if not _HOST.fullmatch(host):
        raise ScopeError(f"unsupported host: {host!r}")
    return host


def _port_of(parts: SplitResult) -> int | None:
    try:
        return parts.port or DEFAULT_PORTS.get(parts.scheme)
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class HostRule:
    """A host, or ``*.host`` for its subdomains. Without a port, only 80 and 443 match."""

    host: str
    port: int | None = None

    @classmethod
    def parse(cls, text: str) -> Self:
        host, separator, port = text.strip().rpartition(":")
        if not separator:
            return cls(_normalise_host(port))
        if not port.isdigit() or not 0 < int(port) < 65536:
            raise ScopeError(f"invalid port in {text!r}")
        return cls(_normalise_host(host), int(port))

    @classmethod
    def from_url(cls, url: str) -> Self:
        try:
            parts = urlsplit(url)
            explicit_port = parts.port
        except ValueError as error:
            raise ScopeError(f"invalid URL: {url!r}") from error
        if parts.scheme not in DEFAULT_PORTS or not parts.hostname:
            raise ScopeError(f"expected an http or https URL, got {url!r}")
        return cls(_normalise_host(parts.hostname), explicit_port)

    def matches(self, host: str, port: int | None) -> bool:
        ports = {self.port} if self.port else set(DEFAULT_PORTS.values())
        if port not in ports:
            return False
        if self.host.startswith("*."):
            return host.endswith(self.host[1:])
        return host == self.host


class Scope:
    def __init__(self, rules: Iterable[HostRule]) -> None:
        self.rules = tuple(dict.fromkeys(rules))
        if not self.rules:
            raise ScopeError("a scope needs at least one host")

    @classmethod
    def for_session(cls, urls: Iterable[str], extra_hosts: Iterable[str] = ()) -> Self:
        return cls([*map(HostRule.from_url, urls), *map(HostRule.parse, extra_hosts)])

    def allows(self, url: str) -> bool:
        try:
            parts = urlsplit(url)
        except ValueError:
            return False
        if parts.scheme not in DEFAULT_PORTS or not parts.hostname:
            return False
        host, port = parts.hostname.lower().rstrip("."), _port_of(parts)
        return any(rule.matches(host, port) for rule in self.rules)

    def resolver_flag(self) -> str:
        """Chromium flag that makes every host outside the scope unresolvable.

        It ignores ports and paths, so it backs up request interception, never replaces it.
        """
        excluded = " , ".join(
            f"EXCLUDE {host}" for host in dict.fromkeys(rule.host for rule in self.rules)
        )
        return f"--host-resolver-rules=MAP * ~NOTFOUND , {excluded}"

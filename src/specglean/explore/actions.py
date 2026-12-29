"""Find what can be done on a page and drop everything that could change something."""

import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from urllib.parse import urldefrag, urljoin

from playwright.async_api import ElementHandle, Page
from pydantic import BaseModel, ValidationError

from specglean.policy.engine import is_unsafe_path

MAX_CONTROLS = 400

_SNAPSHOT = """() => {
  const visible = (e) => {
    const box = e.getBoundingClientRect(), style = getComputedStyle(e);
    return box.width > 0 && box.height > 0 && style.visibility !== 'hidden' && !e.disabled;
  };
  const text = (e) => (e.getAttribute('aria-label') || e.innerText || e.placeholder || e.title
    || '').replace(/\\s+/g, ' ').trim().slice(0, 80);
  const query = 'a[href], button, [role=button], [role=tab], summary, select, '
    + 'input[type=search], input[type=text], input:not([type])';
  const elements = [...document.querySelectorAll(query)].filter(visible).slice(0, 400);
  return {
    elements,
    page: {
      scrollable: document.documentElement.scrollHeight > innerHeight + 100,
      controls: elements.map((e) => ({
        tag: e.tagName.toLowerCase(),
        label: text(e),
        href: typeof e.href === 'string' ? e.href : '',
        hint: [e.type, e.name, e.id, e.getAttribute('role')].filter(Boolean).join(' '),
        submits: e.tagName === 'BUTTON' && e.type === 'submit' && !!e.form,
        method: e.form ? e.form.method : '',
        options: e.tagName === 'SELECT' ? e.options.length : 0,
      })),
    },
  };
}"""


class _Control(BaseModel):
    tag: str
    label: str
    href: str
    hint: str
    submits: bool
    method: str
    options: int


class _PageInfo(BaseModel):
    scrollable: bool
    controls: list[_Control]


class Kind(StrEnum):
    OPEN = "open"
    CLICK = "click"
    SEARCH = "search"
    SELECT = "select"
    SCROLL = "scroll"


@dataclass(frozen=True, slots=True)
class Action:
    kind: Kind
    label: str
    """Visible text, already redacted."""
    target: str
    """Redacted route for links, or the page where the control lives. Never a real URL."""
    url: str | None = field(default=None, repr=False)
    element: ElementHandle | None = field(default=None, repr=False, compare=False)
    text: str | None = field(default=None, repr=False)
    """What to type or how far to go; decided by code, never by a model."""


# English and Spanish. A control whose label matches is never offered to anyone.
_FORBIDDEN = re.compile(
    r"\b(add to|basket|buy|cancel|cart|check ?out|confirm|delete|deactivate|donate|download|"
    r"join|log ?(in|out|off)|order now|pay|place order|post|publish|purchase|register|remove|"
    r"reply|report|reserve|book now|save|send|share|sign ?(in|up|out|off)|submit|subscribe|"
    r"unsubscribe|upload|vote|"
    r"a[ñn]adir|borrar|carrito|cerrar sesi[oó]n|cesta|comprar|confirmar|descargar|eliminar|"
    r"enviar|guardar|iniciar sesi[oó]n|pagar|publicar|quitar|registr\w+|reservar|"
    r"suscrib\w+|votar)\b",
    re.IGNORECASE,
)
_SEARCH = re.compile(r"search|quer[iy]|\bq\b|find|filter|keyword|busca|filtr", re.IGNORECASE)
_WORD = re.compile(r"[^\W\d_]{3,12}")


def is_forbidden(label: str) -> bool:
    return bool(_FORBIDDEN.search(label))


def search_terms(labels: Iterable[str]) -> list[str]:
    """Words that repeat on the page are likely to have results. Always the same order."""
    words = Counter(word.lower() for label in labels for word in _WORD.findall(label))
    ranked = sorted(words, key=lambda word: (-words[word], word))
    return [word for word in ranked if not is_forbidden(word)][:5]


async def read_actions(
    page: Page,
    *,
    in_scope: Callable[[str], bool],
    route: Callable[[str], str],
    redact: Callable[[str], str],
) -> list[Action]:
    """List the harmless actions of the current page, in document order."""
    snapshot = await page.evaluate_handle(_SNAPSHOT)
    try:
        raw = await (await snapshot.get_property("page")).json_value()
        # The page controls this data, so it is validated like any other input.
        info = _PageInfo.model_validate(raw)
    except ValidationError:
        return []
    elements = await snapshot.get_property("elements")
    here = route(page.url)
    actions: list[Action] = []
    links = [control.label for control in info.controls if control.tag == "a"]
    terms = search_terms(links) or ["a"]
    for index, control in enumerate(info.controls[:MAX_CONTROLS]):
        label = redact(control.label)
        if control.tag == "a":
            if url := _link(page.url, control.href, in_scope):
                if not is_forbidden(control.label):
                    actions.append(Action(Kind.OPEN, label, route(url), url=url))
                continue
            if control.href != f"{urldefrag(page.url)[0]}#":
                continue  # Only href="#" is a button in disguise.
        kind = _control_kind(control)
        if kind is None or is_forbidden(control.label):
            continue
        element = (await elements.get_property(str(index))).as_element()
        if element is None:
            continue
        if kind is Kind.SEARCH:
            actions += [
                Action(kind, f"{label or 'search'} #{number}", here, element=element, text=term)
                for number, term in enumerate(terms[:2], start=1)
            ]
        else:
            actions.append(Action(kind, label, here, element=element))
    if info.scrollable:
        actions.append(Action(Kind.SCROLL, "scroll to the end", here))
    return actions


def _link(base: str, href: str, in_scope: Callable[[str], bool]) -> str | None:
    try:
        url = urljoin(base, href)
    except ValueError:
        return None
    plain, fragment = urldefrag(url)
    if not fragment.startswith(("/", "!/")):  # "#/orders" is a route, "#top" is not.
        url = plain
    if url == base or plain == "" or not in_scope(url) or is_unsafe_path(url):
        return None
    return url


def _control_kind(control: _Control) -> Kind | None:
    if control.tag == "input":
        searches = _SEARCH.search(f"{control.hint} {control.label}")
        return Kind.SEARCH if searches and control.method in ("", "get") else None
    if control.tag == "select":
        return Kind.SELECT if control.options > 1 else None
    # A submit button sends a form, and an unlabelled one could do anything.
    return Kind.CLICK if control.label and not control.submits else None


async def perform(page: Page, action: Action) -> None:
    """Carry out an action other than ``OPEN``. Raises Playwright errors."""
    if action.kind is Kind.SCROLL:
        for _ in range(3):
            await page.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
            await page.wait_for_timeout(250)
        return
    if action.element is None:
        raise ValueError(f"{action.kind} needs an element")
    if action.kind is Kind.CLICK:
        await action.element.click(timeout=3000)
    elif action.kind is Kind.SELECT:
        await action.element.select_option(index=1, timeout=3000)
    elif action.kind is Kind.SEARCH:
        await action.element.fill("", timeout=3000)
        await action.element.type(action.text or "a", delay=60, timeout=5000)
        await page.wait_for_timeout(400)  # Suggestions are usually debounced.
        await action.element.press("Enter", timeout=3000)

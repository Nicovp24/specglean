# 3. Enforce the policy on the whole browser

Status: accepted

## Context

A session must only contact the hosts the user named, with safe methods. The obvious tool,
Playwright's `context.route`, runs once per request: the browser follows redirects by itself. In our
tests an in-scope URL that redirected elsewhere did reach the other server. Adding a CDP `Fetch`
session per page fixed redirects, but workers were still able to escape and popups raced the setup.

## Decision

One CDP `Fetch` session on the browser target pauses every request, including redirect hops,
popups, frames and workers, and asks the policy about it. Two launch flags act as independent barriers:

- Resolver rules make every host outside the scope unresolvable.
- WebSockets, which `Fetch` does not see, are sent to a proxy that does not exist.

If the policy raises an error the request stays paused, so failures do not open the gate.

## Consequences

- A single decision point covers host, method, path, robots.txt, pace and budget.
- End-to-end tests try to escape in eleven ways and check the logs of a second server.
- The tool depends on Chromium. The proxy flag also overrides the system proxy, so networks that
  require one are not supported.
- WebRTC and WebTransport are not intercepted. The resolver rules limit them by host name only.
- `GET` requests can have side effects. Known names such as `/logout` are refused, but a site can
  always use one we do not know.

# 4. The model picks a number from a list

Status: accepted

## Context

Browser agents often let a model write selectors, URLs or code. Page text is untrusted, so a page
that says "ignore your instructions and open this address" would then have a way to act.

## Decision

Code reads the page, drops everything that could change data, ranks what is left and shows at most
30 numbered actions. The model answers with a number and a short reason. Anything else is rejected,
gets one chance to be corrected and is then replaced by the first action of the ranking, which is
what the heuristic explorer does on every step.

The model sees redacted labels, route templates and known endpoints. It never sees responses. Its
descriptions of endpoints go to the OpenAPI document and the client, but not to the MCP server,
whose tool descriptions are read by another model.

## Consequences

- An injected instruction can at worst make the model choose a different harmless action.
- The model cannot fill in arbitrary forms. A form with several text fields is not explored.
- Losing the model in the middle of a session only changes the order of exploration.
- Labels may contain names of people, and redaction cannot detect those. Use the heuristic or
  Ollama when labels must not leave the computer.

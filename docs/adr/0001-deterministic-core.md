# 1. The code decides, the model assists

Status: accepted

## Context

An LLM can read captured traffic and write a specification directly. Similar tools do. The result
changes between runs, cannot be tested against a reference and costs a call per site.

## Decision

Capture, route grouping, schema inference and code generation are deterministic functions of the
stored traffic. A model may only choose the next action from a closed list and suggest names and
descriptions, and its output is validated with Pydantic. Everything works without a model.

## Consequences

- The same capture always produces the same output, so tests and the benchmark compare against
  exact expectations.
- Heuristics need explicit handling of ambiguous cases that a model might guess right.
- Swapping or removing the model cannot break the generated code.

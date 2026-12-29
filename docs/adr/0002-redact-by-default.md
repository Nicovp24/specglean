# 2. Store shapes, not values

Status: accepted

## Context

Responses may contain personal data. Pattern matching finds emails and tokens, but not a person's
name in a field called `label`. A filter that removes known patterns fails open.

## Decision

Values never reach the disk by default. Each one becomes its type, its format (`uuid`, `date`,
`email`...) and an HMAC-SHA256 digest. The key is random, lives in memory and dies with the session,
so small values such as ages cannot be recovered by trying them all. Equal values share a digest
within a session, which is what route grouping needs.

`--keep-values` stores values for sites with test data, and still hides sensitive names and formats.
Header values are never read into the model.

## Consequences

- Generated examples and enum detection need `--keep-values`.
- Digests from different sessions cannot be compared.
- Readable path segments and JSON keys are kept because they are the API's structure. A name used as
  a slug (`/users/ana-example`) or as a plain key is therefore stored. This is a known limitation.

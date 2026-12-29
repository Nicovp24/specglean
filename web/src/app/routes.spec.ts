import { describe, expect, it } from 'vitest';
import { tokenize } from './highlight';
import { Endpoint } from './models';
import { toRows } from './routes';

const endpoint = (path: string, method = 'GET'): Endpoint => ({
  method,
  origin: 'https://shop.test',
  path: path.split('/'),
  name: 'x',
  query: [],
  fields: [],
  executed: true,
  samples: 1,
});

describe('toRows', () => {
  it('quiets the part shared with the row above, but never the last segment', () => {
    const [group] = toRows([endpoint('api/products'), endpoint('api/products/{id}')]);
    expect(group?.rows[1]?.segments.map((segment) => segment.shared)).toEqual([true, true, false]);
    const [same] = toRows([endpoint('api/cart'), endpoint('api/cart', 'POST')]);
    expect(same?.rows[1]?.segments.at(-1)?.shared).toBe(false);
  });

  it('gives a new key when a literal turns into a parameter, so the row is marked again', () => {
    const before = toRows([endpoint('tags/a')])[0]?.rows[0]?.key;
    expect(toRows([endpoint('tags/{tag}')])[0]?.rows[0]?.key).not.toBe(before);
  });
});

describe('tokenize', () => {
  it('loses no text', () => {
    const source =
      'def f(a: int = 3) -> None:\n    """Doc # not a comment"""\n    return "<b>"  # x\n';
    const tokens = tokenize(source);
    expect(tokens.map((token) => token.text).join('')).toBe(source);
    expect(tokens.filter((token) => token.kind === 'comment').map((token) => token.text)).toEqual([
      '# x',
    ]);
  });
});

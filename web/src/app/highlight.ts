export interface Token {
  readonly text: string;
  readonly kind: 'plain' | 'string' | 'keyword' | 'comment' | 'number';
}

const PATTERN =
  /("""[\s\S]*?"""|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|(#.*)|\b(async|await|class|def|except|for|from|if|import|in|is|not|raise|return|self|try|with|as|None|True|False|true|false|null)\b|\b(\d+(?:\.\d+)?)\b/g;
const KINDS = ['string', 'comment', 'keyword', 'number'] as const;

/** Enough colour to read generated Python and JSON. Returns text, never markup. */
export function tokenize(source: string): Token[] {
  const tokens: Token[] = [];
  let end = 0;
  for (const match of source.matchAll(PATTERN)) {
    if (match.index > end) tokens.push({ text: source.slice(end, match.index), kind: 'plain' });
    const group = KINDS.findIndex((_, index) => match[index + 1] !== undefined);
    tokens.push({ text: match[0], kind: KINDS[group] ?? 'plain' });
    end = match.index + match[0].length;
  }
  if (end < source.length) tokens.push({ text: source.slice(end), kind: 'plain' });
  return tokens;
}

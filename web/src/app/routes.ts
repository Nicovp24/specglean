import { Endpoint } from './models';

export interface Segment {
  readonly text: string;
  readonly parameter: boolean;
  /** Repeated from the row above, so it is drawn quietly and the rows read as a tree. */
  readonly shared: boolean;
}

export interface Row {
  readonly key: string;
  readonly endpoint: Endpoint;
  readonly segments: readonly Segment[];
}

export interface OriginRows {
  readonly origin: string;
  readonly rows: readonly Row[];
}

export function toRows(endpoints: readonly Endpoint[]): OriginRows[] {
  const groups = new Map<string, Row[]>();
  for (const endpoint of endpoints) {
    const rows = groups.get(endpoint.origin) ?? [];
    groups.set(endpoint.origin, rows);
    const above = rows.at(-1)?.endpoint.path ?? [];
    let shared = true;
    const segments = endpoint.path.map((text, index) => {
      shared = shared && above[index] === text && index < endpoint.path.length - 1;
      return { text, parameter: text.startsWith('{'), shared };
    });
    const key = `${endpoint.method} ${endpoint.origin}/${endpoint.path.join('/')}`;
    rows.push({ key, endpoint, segments });
  }
  return [...groups].map(([origin, rows]) => ({ origin, rows }));
}

export type Status = 'idle' | 'running' | 'finished' | 'failed';
export type Agent = 'heuristic' | 'gemini' | 'ollama';

export interface Endpoint {
  readonly method: string;
  readonly origin: string;
  readonly path: readonly string[];
  readonly name: string;
  readonly query: readonly string[];
  readonly fields: readonly string[];
  readonly executed: boolean;
  readonly samples: number;
}

export interface LogEntry {
  readonly kind: 'step' | 'page' | 'problem';
  readonly text: string;
  readonly detail: string;
  /** Endpoints first seen after this entry and before the next one. */
  readonly found: number;
}

export interface Blocked {
  readonly reason: string;
  readonly method: string;
  readonly origin: string;
  readonly count: number;
}

/** Mirrors `Snapshot` in src/specglean/server/live.py. */
export interface Snapshot {
  readonly status: Status;
  readonly url: string;
  readonly agent: string;
  readonly max_steps: number;
  readonly requests: number;
  readonly stop_reason: string;
  readonly problem: string;
  readonly page: string;
  readonly endpoints: readonly Endpoint[];
  readonly log: readonly LogEntry[];
  readonly blocked: readonly Blocked[];
  readonly files: Readonly<Record<string, string>>;
}

export interface SessionRequest {
  readonly url: string;
  readonly agent: Agent;
  readonly allow_hosts: readonly string[];
  readonly max_steps: number;
  readonly rate: number;
}

export const EMPTY: Snapshot = {
  status: 'idle',
  url: '',
  agent: '',
  max_steps: 0,
  requests: 0,
  stop_reason: '',
  problem: '',
  page: '',
  endpoints: [],
  log: [],
  blocked: [],
  files: {},
};

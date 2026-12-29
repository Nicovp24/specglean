import { Injectable, signal } from '@angular/core';
import { EMPTY, SessionRequest, Snapshot } from './models';

const TOKEN_KEY = 'specglean-token';

function readToken(): string {
  const given = new URLSearchParams(location.hash.slice(1)).get('token');
  if (given) {
    sessionStorage.setItem(TOKEN_KEY, given);
    history.replaceState(null, '', location.pathname);
  }
  return given ?? sessionStorage.getItem(TOKEN_KEY) ?? '';
}

/** Connection with the local server: one socket for updates, plain requests for commands. */
@Injectable({ providedIn: 'root' })
export class Live {
  private readonly token = readToken();
  private readonly state = signal<Snapshot>(EMPTY);
  private readonly online = signal(false);

  readonly snapshot = this.state.asReadonly();
  readonly connected = this.online.asReadonly();
  readonly hasToken = this.token !== '';
  /** Called with every JPEG frame. Frames skip signals because only the canvas needs them. */
  onFrame: (frame: Blob) => void = () => undefined;

  constructor() {
    if (this.hasToken) this.connect();
  }

  private connect(): void {
    const socket = new WebSocket(`ws://${location.host}/api/live`);
    socket.binaryType = 'blob';
    socket.onopen = () => {
      socket.send(this.token);
      this.online.set(true);
    };
    socket.onmessage = (event: MessageEvent<string | Blob>) => {
      if (typeof event.data === 'string') this.state.set(JSON.parse(event.data) as Snapshot);
      else this.onFrame(event.data);
    };
    socket.onclose = () => {
      this.online.set(false);
      setTimeout(() => this.connect(), 1500);
    };
  }

  /** Resolves to a problem the user can act on, or to an empty string. */
  async start(request: SessionRequest): Promise<string> {
    return this.command('POST', request);
  }

  async stop(): Promise<string> {
    return this.command('DELETE');
  }

  async archive(): Promise<Blob | null> {
    const response = await fetch('/api/archive', { headers: this.headers() });
    return response.ok ? response.blob() : null;
  }

  private headers(): Record<string, string> {
    return { Authorization: `Bearer ${this.token}`, 'Content-Type': 'application/json' };
  }

  private async command(method: string, body?: SessionRequest): Promise<string> {
    try {
      const response = await fetch('/api/session', {
        method,
        headers: this.headers(),
        ...(body ? { body: JSON.stringify(body) } : {}),
      });
      return response.ok ? '' : describe(await response.json());
    } catch {
      return 'The server does not answer. Check the terminal where specglean is running.';
    }
  }
}

function describe(answer: unknown): string {
  const detail = (answer as { detail?: unknown }).detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item: { loc?: unknown[]; msg?: string }) => `${String(item.loc?.at(-1))}: ${item.msg}`)
      .join('. ');
  }
  return 'The server rejected the request.';
}

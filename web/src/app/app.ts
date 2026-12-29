import { NgTemplateOutlet } from '@angular/common';
import { Component, ElementRef, computed, effect, inject, signal, viewChild } from '@angular/core';
import { tokenize } from './highlight';
import { Live } from './live';
import { Agent } from './models';
import { toRows } from './routes';

const BROWSER = 'Browser';
const REASONS: Readonly<Record<string, string>> = {
  out_of_scope: 'other host',
  unsafe_method: 'could change data',
  unsafe_path: 'risky address',
  robots: 'robots.txt',
  page_limit: 'page limit',
  budget: 'limit reached',
  websocket: 'WebSocket',
};
const SAMPLE = [
  { method: 'GET', shared: '', path: '/products' },
  { method: 'GET', shared: '/products', path: '/{product_id}' },
  { method: 'GET', shared: '/products/{product_id}', path: '/reviews' },
  { method: 'GET', shared: '', path: '/stores' },
  { method: 'GET', shared: '/stores', path: '/{store_id}' },
  { method: 'POST', shared: '', path: '/cart/items' },
] as const;
const FILES: Readonly<Record<string, string>> = {
  'openapi.json': 'The API description, for any tool that reads OpenAPI',
  'client.py': 'Typed Python client, sync and async',
  'server.py': 'MCP server, so an assistant can use the API',
};
const ENDINGS: Readonly<Record<string, string>> = {
  completed: 'Finished: nothing new left to try.',
  max_steps: 'Finished: reached the step limit.',
  max_seconds: 'Finished: reached the time limit.',
  max_requests: 'Finished: reached the request limit.',
  refused: 'The site refused to continue, so the session stopped.',
  interrupted: 'Stopped.',
};

@Component({
  selector: 'app-root',
  imports: [NgTemplateOutlet],
  templateUrl: './app.html',
  styleUrl: './app.css',
})
export class App {
  protected readonly live = inject(Live);
  protected readonly sample = SAMPLE;
  protected readonly agents: readonly { value: Agent; label: string }[] = [
    { value: 'heuristic', label: 'Heuristic' },
    { value: 'ollama', label: 'Ollama' },
    { value: 'gemini', label: 'Gemini' },
  ];
  private readonly canvas = viewChild<ElementRef<HTMLCanvasElement>>('screen');

  protected readonly snapshot = this.live.snapshot;
  protected readonly running = computed(() => this.snapshot().status === 'running');
  protected readonly origins = computed(() => toRows(this.snapshot().endpoints));
  protected readonly called = computed(
    () => this.snapshot().endpoints.filter((endpoint) => endpoint.executed).length,
  );
  protected readonly observed = computed(() => this.snapshot().endpoints.length - this.called());
  protected readonly idle = computed(() => this.snapshot().status === 'idle');
  protected readonly step = computed(() => this.snapshot().log.at(-1));
  /** Newest first. The first page is entry 0, so every later action keeps its step number. */
  protected readonly history = computed(() => {
    let number = 0;
    return this.snapshot()
      .log.map((entry) => ({ ...entry, number: entry.kind === 'step' ? ++number : null }))
      .reverse();
  });
  protected readonly taken = computed(
    () => this.snapshot().log.filter((entry) => entry.kind === 'step').length,
  );
  /** One mark per action, as tall as what it uncovered, then the steps still allowed. */
  protected readonly marks = computed(() => {
    const done = this.snapshot().log.map((entry) => ({ text: entry.text, found: entry.found }));
    const left = this.running() ? Math.max(0, this.snapshot().max_steps - this.taken()) : 0;
    return [...done, ...Array.from({ length: left }, () => ({ text: '', found: -1 }))];
  });
  protected readonly blockedCount = computed(() =>
    this.snapshot().blocked.reduce((sum, row) => sum + row.count, 0),
  );
  protected readonly files = computed(() =>
    Object.keys(this.snapshot().files).map((name) => ({ name, about: FILES[name] ?? '' })),
  );
  protected readonly ending = computed(() => ENDINGS[this.snapshot().stop_reason] ?? '');
  protected readonly foreign = computed(() =>
    this.snapshot().blocked.some((row) => row.reason === 'out_of_scope'),
  );

  protected readonly tabs = computed(() => [BROWSER, ...Object.keys(this.snapshot().files)]);
  private readonly wanted = signal(BROWSER);
  protected readonly tab = computed(() =>
    this.tabs().includes(this.wanted()) ? this.wanted() : BROWSER,
  );
  protected readonly source = computed(() => this.snapshot().files[this.tab()] ?? '');
  protected readonly tokens = computed(() => tokenize(this.source()));

  protected readonly opened = signal<ReadonlySet<string>>(new Set());
  protected readonly problem = signal('');
  protected readonly copied = signal(false);
  protected readonly hasFrame = signal(false);
  private frame: Blob | null = null;
  protected readonly dark = signal(initialTheme());

  constructor() {
    this.live.onFrame = (frame) => void this.draw(frame);
    // The first frame can arrive before the canvas exists.
    effect(() => {
      if (this.canvas() && this.frame) void this.draw(this.frame);
    });
    effect(() => {
      document.documentElement.dataset['theme'] = this.dark() ? 'dark' : 'light';
    });
  }

  private async draw(frame: Blob): Promise<void> {
    this.frame = frame;
    const canvas = this.canvas()?.nativeElement;
    const context = canvas?.getContext('2d');
    if (!canvas || !context) return;
    const image = await createImageBitmap(frame);
    if (canvas.width !== image.width || canvas.height !== image.height) {
      canvas.width = image.width;
      canvas.height = image.height;
    }
    context.drawImage(image, 0, 0);
    image.close();
    this.hasFrame.set(true);
  }

  protected async start(event: Event): Promise<void> {
    event.preventDefault();
    this.frame = null;
    this.hasFrame.set(false);
    const form = new FormData(event.target as HTMLFormElement);
    const text = (name: string): string => String(form.get(name) ?? '').trim();
    const url = text('url');
    this.wanted.set(BROWSER);
    this.opened.set(new Set());
    this.problem.set(
      await this.live.start({
        url: /^[a-z]+:\/\//i.test(url) ? url : `https://${url}`,
        agent: text('agent') as Agent,
        allow_hosts: text('hosts')
          .split(/[\s,]+/)
          .filter(Boolean),
        max_steps: Number(text('steps')),
        rate: Number(text('rate')),
      }),
    );
  }

  protected async stop(): Promise<void> {
    this.problem.set(await this.live.stop());
  }

  /** Height of a mark in percent. Even one discovery must stand out from none. */
  protected height(found: number): number {
    return found > 0 ? Math.min(100, 40 + found * 15) : 14;
  }

  protected select(tab: string): void {
    this.wanted.set(tab);
    this.copied.set(false);
  }

  protected moveTab(event: KeyboardEvent): void {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (!step) return;
    const tabs = this.tabs();
    const next = tabs.at((tabs.indexOf(this.tab()) + step) % tabs.length);
    if (next) this.select(next);
    const list = event.currentTarget as HTMLElement;
    queueMicrotask(() => list.querySelector<HTMLElement>('[aria-selected=true]')?.focus());
  }

  protected toggle(key: string): void {
    const next = new Set(this.opened());
    if (!next.delete(key)) next.add(key);
    this.opened.set(next);
  }

  protected reason(code: string): string {
    return REASONS[code] ?? code;
  }

  protected switchTheme(): void {
    this.dark.update((dark) => !dark);
    localStorage.setItem('specglean-theme', this.dark() ? 'dark' : 'light');
  }

  protected async copy(): Promise<void> {
    await navigator.clipboard.writeText(this.source());
    this.copied.set(true);
  }

  protected download(): void {
    save(new Blob([this.source()], { type: 'text/plain' }), this.tab());
  }

  protected async downloadAll(): Promise<void> {
    const archive = await this.live.archive();
    if (archive) save(archive, 'specglean.zip');
  }
}

function initialTheme(): boolean {
  const saved = localStorage.getItem('specglean-theme');
  return saved ? saved === 'dark' : !matchMedia('(prefers-color-scheme: light)').matches;
}

function save(content: Blob, name: string): void {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(content);
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

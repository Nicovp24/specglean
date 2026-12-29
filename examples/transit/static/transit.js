const main = document.querySelector('main');
let leave = () => {};

function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value);
  }
  node.append(...children);
  return node;
}
const get = async (path) => {
  const response = await fetch(`/data/v1/${path}`);
  if (!response.ok) throw new Error(`Status ${response.status}`);
  return response.json();
};

const views = {
  async lines(code) {
    if (!code) {
      const { lines } = await get('lines');
      main.append(el('h1', {}, 'Lines'), el('ul', {}, ...lines.map((line) =>
        el('li', {}, el('a', { href: `#/lines/${line.code}` }, line.displayName), ` ${line.stopCount} stops`))));
      return;
    }
    const line = await get(`lines/${code}`);
    const board = el('ul');
    const tab = (name, direction) => el('button', {
      role: 'tab', type: 'button', 'aria-selected': String(direction === 'out'),
      onclick: async (event) => {
        for (const item of tabs.children) item.setAttribute('aria-selected', String(item === event.target));
        await show(direction);
      },
    }, name);
    const tabs = el('div', { role: 'tablist' }, tab('Outbound', 'out'), tab('Inbound', 'back'));
    const show = async (direction) => {
      const departures = await get(`lines/${code}/departures?direction=${direction}`);
      board.replaceChildren(...departures.map((item) => el('li', {}, item.leavesAt.slice(11, 16))));
    };
    const star = () => fetch('/data/v1/favourites', {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ code }),
    });
    main.append(el('h1', {}, line.displayName), el('button', { type: 'button', onclick: star }, 'Favourite'), tabs, board);
    await show('out');
  },
  async stops(id) {
    if (id) {
      const [stop, arrivals] = await Promise.all([get(`stops/${id}`), get(`stops/${id}/arrivals`)]);
      main.append(el('h1', {}, stop.title), ...Object.entries(arrivals).map(([line, minutes]) =>
        el('p', {}, `${line}: ${minutes.join(', ')} min`)));
      return;
    }
    const list = el('ul');
    let offset = 0, total = 1, busy = false;
    const more = async () => {
      if (busy || offset >= total) return;
      busy = true;
      const page = await get(`stops?offset=${offset}&limit=12`);
      total = page.total;
      offset += page.results.length;
      list.append(...page.results.map((stop) => el('li', {}, el('a', { href: `#/stops/${stop.stopId}` }, stop.title))));
      busy = false;
    };
    const onScroll = () => { if (innerHeight + scrollY > document.body.scrollHeight - 200) more(); };
    addEventListener('scroll', onScroll);
    leave = () => removeEventListener('scroll', onScroll);
    main.append(el('h1', {}, 'Stops'), list);
    await more();
  },
  async alerts(id) {
    if (id) {
      const alert = await get(`alerts/${id}`);
      main.append(el('h1', {}, alert.headline), el('p', {}, alert.endsOn ?? 'Until further notice'));
      return;
    }
    const list = el('ul');
    const load = async (severity) => {
      const alerts = await get(`alerts${severity ? `?severity=${severity}` : ''}`);
      list.replaceChildren(...alerts.map((alert) => el('li', {}, el('a', { href: `#/alerts/${alert.id}` }, alert.headline))));
    };
    main.append(el('h1', {}, 'Alerts'), el('select', { 'aria-label': 'Severity', onchange: (event) => load(event.target.value) },
      el('option', { value: '' }, 'All'), el('option', { value: 'major' }, 'Major'), el('option', { value: 'minor' }, 'Minor')), list);
    await load('');
  },
  async journey() {
    const results = el('ul');
    const plan = async (event) => {
      event.preventDefault();
      const form = new FormData(event.target);
      const found = await get(`journeys?${new URLSearchParams(form)}`);
      results.replaceChildren(...found.map((item) => el('li', {}, `${item.minutes} min, ${item.legs.join(' then ')}`)));
    };
    main.append(el('h1', {}, 'Journeys'), el('form', { onsubmit: plan },
      el('input', { name: 'origin', 'aria-label': 'From', required: '' }),
      el('input', { name: 'destination', 'aria-label': 'To', required: '' }),
      el('button', {}, 'Plan')), results);
  },
};

async function render() {
  leave();
  leave = () => {};
  const [name = 'lines', id] = location.hash.slice(2).split('/').filter(Boolean);
  main.replaceChildren();
  try {
    await (views[name] ?? views.lines)(id);
  } catch (error) {
    main.replaceChildren(el('p', { role: 'alert' }, error.message));
  }
}
addEventListener('hashchange', render);
const status = await get('status');
document.querySelector('#status').textContent = status.ok ? 'Good service' : 'Disrupted';
await render();

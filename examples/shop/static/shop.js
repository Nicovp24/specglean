import { drawing, room } from "/static/art.js";

const view = document.querySelector("#view");

/** Build an element; children are always inserted as text or nodes, never as HTML. */
function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value);
  }
  node.append(...children);
  return node;
}

async function api(path) {
  const response = await fetch(`/api${path}`);
  if (!response.ok) throw new Error(`Request failed with status ${response.status}`);
  return response.json();
}

function send(method, path, body) {
  return fetch(`/api${path}`, {
    method,
    headers: { "content-type": "application/json" },
    body: body && JSON.stringify(body),
  });
}

const money = (value) => `${value.toFixed(2)} EUR`;

function productGrid(products) {
  return el("ul", { class: "grid" }, ...products.map((product) =>
    el("li", { class: product.in_stock ? product.category : `${product.category} gone` },
      el("div", { class: "tile" }, drawing(product.category, product.name)),
      el("a", { href: `/product/${product.id}` }, product.name),
      el("span", { class: "price" }, money(product.price)),
      el("span", { class: "muted" }, product.in_stock ? "In stock" : "Sold out"),
      ...(product.discount_percent ? [el("span", { class: "offer" }, `${product.discount_percent}% off`)] : []))));
}

function listing(category) {
  const state = { page: 1, sort: "name" };
  const results = el("div");
  const position = el("span");
  async function refresh() {
    const query = new URLSearchParams({ page: state.page, sort: state.sort });
    if (category) query.set("category", category);
    const data = await api(`/products?${query}`);
    const pages = Math.ceil(data.total / data.page_size);
    position.textContent = `Page ${data.page} of ${pages}`;
    previous.disabled = state.page <= 1;
    next.disabled = state.page >= pages;
    results.replaceChildren(productGrid(data.items));
  }
  const turn = (step) => () => { state.page += step; refresh(); };
  const previous = el("button", { type: "button", onclick: turn(-1) }, "Previous");
  const next = el("button", { type: "button", onclick: turn(1) }, "Next");
  const sort = el("button", {
    type: "button",
    onclick: () => { state.sort = state.sort === "name" ? "price" : "name"; state.page = 1; refresh(); },
  }, "Change order");
  return { node: el("section", {}, el("div", { class: "controls" }, previous, position, next, sort), results), refresh };
}

async function home() {
  const products = listing();
  view.append(
    el("section", { class: "hero" },
      el("div", {},
        el("h1", {}, "Furniture for people who work from the kitchen table"),
        el("p", {}, "Desks, chairs, lamps and shelves in six materials.")),
      room()),
    el("h2", {}, "Featured"));
  view.append(productGrid(await api("/products/featured")));
  view.append(el("h2", {}, "All products"), products.node);
  await products.refresh();
}

async function category(slug) {
  const details = await api(`/categories/${encodeURIComponent(slug)}`);
  const products = listing(slug);
  view.append(el("h1", {}, details.name), el("p", { class: "lead" }, `${details.product_count} pieces in six materials`), products.node);
  await products.refresh();
}

async function product(id) {
  // Page-load side effect: an explorer must block it without breaking the page.
  send("POST", "/views", { product_id: Number(id) }).catch(() => {});
  const details = await api(`/products/${encodeURIComponent(id)}`);
  const reviews = el("ul", { class: "reviews" });
  let cursor = null;
  const more = el("button", { type: "button", onclick: loadReviews }, "More reviews");
  async function loadReviews() {
    const page = await api(`/products/${encodeURIComponent(id)}/reviews${cursor ? `?cursor=${cursor}` : ""}`);
    reviews.append(...page.items.map((review) => el("li", {},
      el("span", { class: "stars", role: "img", "aria-label": `${review.rating} out of 5` },
        "\u2605".repeat(review.rating), el("i", {}, "\u2605".repeat(5 - review.rating))),
      review.comment)));
    cursor = page.next_cursor;
    more.hidden = !cursor;
  }
  const { width_cm: width, height_cm: height, depth_cm: depth } = details.dimensions;
  view.append(
    el("section", { class: "product" },
      el("figure", { class: `tile ${details.category}` },
        drawing(details.category, details.name),
        el("figcaption", {},
          el("span", { class: "width" }, `${width} cm`),
          el("span", { class: "height" }, `${height} cm`))),
      el("div", {},
        el("h1", {}, details.name),
        el("p", { class: "price" }, money(details.price)),
        el("p", {}, details.description),
        el("dl", {},
          el("dt", {}, "Depth"), el("dd", {}, `${depth} cm`),
          el("dt", {}, "Warranty"), el("dd", {}, details.warranty_months ? `${details.warranty_months} months` : "None"),
          el("dt", {}, "Availability"), el("dd", {}, details.in_stock ? "In stock" : "Sold out")),
        el("div", { class: "controls" },
          el("button", { class: "main", type: "button", onclick: () => send("POST", "/cart/items", { product_id: details.id, quantity: 1 }) }, "Add to cart"),
          el("button", { type: "button", onclick: () => send("DELETE", `/cart/items/${details.id}`) }, "Remove from cart")))),
    el("h2", {}, "Reviews"), reviews, more);
  await loadReviews();
}

async function search() {
  const query = new URLSearchParams(location.search).get("q") ?? "";
  const data = await api(`/search?${new URLSearchParams({ q: query })}`);
  view.append(el("h1", {}, `${data.total} results`), productGrid(data.items));
}

async function stores() {
  const all = await api("/stores");
  view.append(el("h1", {}, "Stores"), el("ul", { class: "stores" }, ...all.map((store) =>
    el("li", {}, el("a", { href: `/store/${store.id}` }, store.city)))));
}

async function store(id) {
  const details = await api(`/stores/${encodeURIComponent(id)}`);
  view.append(el("h1", {}, details.city), el("p", { class: "lead" }, details.phone));
}

async function account() {
  const profile = await api("/profile");
  view.append(el("h1", {}, "Account"), el("p", { class: "lead" }, profile.email));
}

async function staff() {
  const metrics = await api("/internal/metrics");
  view.append(el("h1", {}, "Staff"), el("p", {}, `Up ${metrics.uptime_seconds}s`));
}

const routes = { "": home, category, product, search, stores, store, account, staff };

async function render() {
  const [name = "", argument] = location.pathname.split("/").filter(Boolean).map(decodeURIComponent);
  view.replaceChildren();
  try {
    await (routes[name] ?? home)(argument);
  } catch (error) {
    view.replaceChildren(el("p", { role: "alert" }, error.message));
  }
}

document.addEventListener("click", (event) => {
  const link = event.target.closest?.("a[href]");
  const path = link && new URL(link.href).pathname;
  if (!link || event.ctrlKey || event.metaKey || /^\/(out|logout)/.test(path)) return;
  event.preventDefault();
  history.pushState({}, "", link.href);
  render();
});
addEventListener("popstate", render);

const searchForm = document.querySelector("#search");
searchForm.addEventListener("submit", (event) => {
  event.preventDefault();
  history.pushState({}, "", `/search?${new URLSearchParams(new FormData(searchForm))}`);
  render();
});
searchForm.q.addEventListener("input", async () => {
  if (searchForm.q.value.length < 2) return;
  const found = await api(`/search/suggestions?${new URLSearchParams({ q: searchForm.q.value })}`);
  document.querySelector("#suggestions").replaceChildren(...found.map((s) => el("option", { value: s.text })));
});

document.querySelector("#newsletter").addEventListener("submit", (event) => {
  event.preventDefault();
  send("POST", "/newsletter", { email: event.target.email.value });
});

async function loadCategories() {
  const all = await api("/categories");
  document.querySelector("#categories").append(
    ...all.map((c) => el("a", { href: `/category/${c.slug}` }, c.name)));
}

// Third-party tracker: out of scope, must never be contacted.
fetch(`${window.SHOP_EXTERNAL_ORIGIN}/track`, { mode: "no-cors" }).catch(() => {});
navigator.sendBeacon("/api/views", new Blob([JSON.stringify({ product_id: 1 })], { type: "application/json" }));

await Promise.all([loadCategories().catch(() => {}), render()]);

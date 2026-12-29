/** Front elevations of the furniture, drawn from the product name. No image is ever requested. */

const COLOURS = {
  Oak: ["#d7a25f", "#a8743a"],
  Walnut: ["#7d5238", "#54351f"],
  Steel: ["#9fb0ba", "#6b7d88"],
  Linen: ["#e9dcc3", "#bfae8d"],
  Birch: ["#ecc98d", "#c39a58"],
  Slate: ["#4d5b66", "#313c45"],
};
const box = (x, y, w, h, fill, r = 1.5) =>
  `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${fill}"/>`;
const line = (d, stroke, w = 4) =>
  `<path d="${d}" fill="none" stroke="${stroke}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"/>`;

/** Each piece stands on y = 130 inside a 200 by 150 frame. */
const PIECES = {
  desks: (studio, a, b) =>
    studio
      ? box(20, 68, 160, 7, a) + box(26, 75, 46, 55, a) + box(26, 92, 46, 1.6, b) + box(26, 110, 46, 1.6, b) +
        box(45, 82, 8, 2.6, b) + box(45, 100, 8, 2.6, b) + box(45, 118, 8, 2.6, b) + box(168, 75, 5, 55, b)
      : box(38, 70, 124, 6, a) + box(48, 76, 104, 15, b) + box(94, 82, 12, 2.6, a) +
        line("M46 78 L40 128 M154 78 L160 128", b, 5),
  chairs: (studio, a, b) =>
    studio
      ? box(66, 36, 68, 50, a, 12) + box(58, 80, 84, 14, a, 7) + box(52, 64, 10, 32, b, 5) + box(138, 64, 10, 32, b, 5) +
        line("M66 96 L60 128 M134 96 L140 128", b, 5)
      : box(72, 32, 56, 9, a, 4) + box(72, 50, 56, 9, a, 4) + box(66, 80, 68, 8, a, 3) +
        line("M75 32 V80 M125 32 V80 M71 88 L66 128 M129 88 L134 128", b, 4.5) + line("M69 108 H131", b, 3),
  lamps: (studio, a, b) =>
    studio
      ? line("M70 128 V48 Q70 26 94 26 H112", b, 4) + `<path d="M94 52 Q96 28 116 28 Q136 28 138 52 Z" fill="${a}"/>` +
        `<circle cx="116" cy="54" r="6" fill="#ffe9a8"/>` + box(48, 125, 44, 5, b, 2.5)
      : `<path d="M80 28 H120 L134 66 H66 Z" fill="${a}"/>` + box(74, 66, 52, 3, "#ffe9a8") +
        line("M100 69 V126", b, 4) + box(78, 125, 44, 5, b, 2.5),
  shelves: (studio, a, b) =>
    (studio
      ? box(40, 22, 5, 108, b) + box(155, 22, 5, 108, b) +
        [24, 50, 76, 102].map((y) => box(40, y, 120, 4.5, a)).join("")
      : box(62, 26, 76, 104, a) + [31, 64, 97].map((y) => box(67, y, 66, 28, b)).join("")) +
    (studio
      ? box(54, 34, 6, 16, "#c8452f") + box(62, 30, 7, 20, "#2f5fa8") + box(71, 36, 5, 14, "#e8b53a") +
        box(120, 62, 18, 14, "#5f9d86", 6) + box(60, 88, 30, 14, a)
      : box(73, 41, 6, 18, "#c8452f") + box(81, 44, 7, 15, "#e8b53a") + box(108, 78, 14, 14, "#5f9d86", 6)),
};

function parse(markup) {
  // Safe: the markup only holds the constants above. Names from the API are used as lookup keys.
  const root = new DOMParser().parseFromString(markup, "image/svg+xml").documentElement;
  root.setAttribute("aria-hidden", "true");
  return document.importNode(root, true);
}

function piece(category, name) {
  const [material, model] = name.split(" ");
  const [light, dark] = COLOURS[material] ?? COLOURS.Oak;
  return (PIECES[category] ?? PIECES.shelves)(model === "Studio", light, dark);
}

export function drawing(category, name) {
  return parse(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 10 200 130">
    <ellipse cx="100" cy="131" rx="78" ry="3" fill="#000" opacity=".1"/>${piece(category, name)}</svg>`);
}

export function room() {
  const place = (x, scale, category, name) =>
    `<g transform="translate(${x} ${170 - 130 * scale}) scale(${scale})">${piece(category, name)}</g>`;
  return parse(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 620 190">
    <rect x="-620" y="170" width="1240" height="20" fill="#123529"/>
    <rect x="392" y="22" width="62" height="78" fill="#e8b53a"/><circle cx="423" cy="61" r="17" fill="#c8452f"/>
    ${place(-24, 1.3, "shelves", "Birch Studio Shelf")}${place(170, 1.05, "lamps", "Linen Studio Lamp")}
    ${place(290, 1.12, "desks", "Oak Studio Desk")}${place(462, 1, "chairs", "Steel Studio Chair")}</svg>`);
}

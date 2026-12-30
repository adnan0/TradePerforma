// Makes the pages of this folder work in a browser: it fills the {{ places }}, <tp-if> and <tp-for>, draws the icons, and reacts to clicks and entries.
// Only for these drafts. In the website, Angular does this work with {{ }}, @if, @for, (click), and an icon component.
const ICONS = {
  overview: '<path d="M4 4h6.5v8.5H4zM13.5 11.5H20V20h-6.5zM4 16h6.5v4H4zM13.5 4H20v4h-6.5z"/>',
  blotter: '<path d="M4 5h16v14H4zM4 9.7h16M4 14.3h16M9.5 9.7V19"/>',
  import: '<path d="M12 4v10.5m0 0-4-4m4 4 4-4M4 15.5V19a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3.5"/>',
  performance: '<path d="M4 4v16h16"/><path d="m7.5 15.5 4-5 3.5 3L19.5 7"/>',
  assistant: '<path d="M5 4.5h14a1 1 0 0 1 1 1v10.5a1 1 0 0 1-1 1h-7L7.5 20.5V17H5a1 1 0 0 1-1-1V5.5a1 1 0 0 1 1-1z"/><path d="m8.7 11 2.3 2.2 4.5-4.7"/>',
  knowledge: '<path d="M12 6.5C10.3 5.2 7.8 4.6 4 4.6v13.2c3.8 0 6.3.6 8 1.9 1.7-1.3 4.2-1.9 8-1.9V4.6c-3.8 0-6.3.6-8 1.9zM12 6.5v13.2"/>',
  events: '<path d="M4.5 9A8 8 0 1 1 4 12"/><path d="M4 4.5V9h4.5M12 8v4.3l3 1.8"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4 4"/>',
  down: '<path d="m7 10 5 5 5-5"/>',
  updown: '<path d="m8 9.5 4-4 4 4M8 14.5l4 4 4-4"/>',
  x: '<path d="m6 6 12 12M18 6 6 18"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  flag: '<path d="M6 20.5V4.5h12l-2.5 4 2.5 4H6"/>',
  info: '<circle cx="12" cy="12" r="8"/><path d="M12 11.2V16M12 8v.1"/>',
  back: '<path d="M19 12H5m5.5-5.5L5 12l5.5 5.5"/>',
  right: '<path d="M5 12h14m-5.5-5.5L19 12l-5.5 5.5"/>',
  up: '<path d="M12 19V5.5m-6 6 6-6 6 6"/>',
  upright: '<path d="M8 16 16.5 7.5M9.5 7.5h7v7"/>',
  trash: '<path d="M5 7h14M9.5 7V4.5h5V7M7 7l.8 12.5h8.4L17 7M10.3 10.5v5.5M13.7 10.5v5.5"/>',
  file: '<path d="M6 3.5h8l4 4v13H6zM14 3.5v4h4"/>',
  columns: '<path d="M4 5h16v14H4zM9.5 5v14M14.7 5v14"/>',
  download: '<path d="M12 4v11m0 0-4-4m4 4 4-4M5 20h14"/>',
  user: '<circle cx="12" cy="8.5" r="4"/><path d="M4.5 20c.8-3.7 3.7-5.5 7.5-5.5s6.7 1.8 7.5 5.5"/>',
  theme: '<path d="M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10z"/>',
  settings: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  link: '<path d="M9 6H5v13h13v-4M13 5h6v6M19 5l-8.5 8.5"/>',
  refresh: '<path d="M19 12a7 7 0 1 1-2.1-5M19.5 4v4.5H15"/>',
  chance: '<path d="M4 18h16M6 18c0-7 2.5-11 6-11s6 4 6 11"/>',
  clock: '<circle cx="12" cy="12" r="8"/><path d="M12 7.5V12l3 2"/>',
  menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  shield: '<path d="M12 3.5 19 6v5.5c0 4.3-2.7 7.3-7 9-4.3-1.7-7-4.7-7-9V6z"/><path d="m8.8 12 2.3 2.2 4.2-4.4"/>',
  buy: '<path d="M12 5 20 19H4z" fill="currentColor"/>',
  sell: '<path d="M12 19 4 5h16z" fill="currentColor"/>',
};

class Prototype {
  constructor(props) { this.props = props; }
  setState(change) { this.state = { ...this.state, ...change }; this.draw(); }
}

/** Draws the page again after every change. The theme and the frame can stand in the address: Main.html?theme=dark&frame=purple */
function show(Page) {
  const props = Object.fromEntries(new URLSearchParams(location.search)), page = window.page = new Page(props);
  const template = document.getElementById("page"), place = document.createElement("div");
  template.after(place);
  page.draw = () => {
    const at = [...place.querySelectorAll("*")].indexOf(document.activeElement), cursor = document.activeElement?.selectionStart, scroll = [scrollX, scrollY];
    const next = document.createDocumentFragment(), values = page.renderVals();
    page.live = [];
    for (const n of template.content.childNodes) fill(n, values, next);
    place.replaceChildren(next);
    if (at >= 0) {
      const again = place.querySelectorAll("*")[at];
      again?.focus({ preventScroll: true });
      if (cursor != null) again?.setSelectionRange?.(cursor, cursor);
    }
    scrollTo(...scroll);
  };
  page.draw();
}

const PLACE = /\{\{\s*([\w.]+)\s*\}\}/g;
const read = (values, path) => path.trim().split(".").reduce((v, key) => v?.[key], values);
const text = (values, source) => source.replace(PLACE, (_, path) => read(values, path) ?? "");

function fill(node, values, out) {
  if (node.nodeType === Node.TEXT_NODE) { out.append(text(values, node.data)); return; }
  if (node.nodeType !== Node.ELEMENT_NODE) return;
  const tag = node.localName, inside = (v, to) => { for (const c of node.childNodes) fill(c, v, to); };
  if (tag === "tp-if") { if (read(values, node.getAttribute("when"))) inside(values, out); return; }
  if (tag === "tp-for") { for (const item of read(values, node.getAttribute("of"))) inside({ ...values, [node.getAttribute("each")]: item }, out); return; }
  if (tag === "tp-icon") { out.append(icon(node)); return; }
  const el = document.createElementNS(node.namespaceURI, tag), last = [];
  for (const { name, value, namespaceURI } of node.attributes) {
    const whole = /^\{\{\s*([\w.]+)\s*\}\}$/.exec(value), v = whole && read(values, whole[1]);
    if (whole && name.startsWith("on")) {
      const event = name === "onchange" && tag === "input" && node.type !== "checkbox" ? "input" : name.slice(2);
      el.addEventListener(event, v);
      page.live.push([el, event]);
    } else if (whole && (name === "checked" || name === "value")) last.push(() => { el[name] = v; });
    else el.setAttributeNS(namespaceURI, name, whole ? v : text(values, value));
  }
  inside(values, el);
  last.forEach((set) => set());
  out.append(el);
}

function icon(node) {
  const size = node.getAttribute("size"), svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const look = { class: node.className, width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "1.7", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" };
  for (const [name, value] of Object.entries(look)) svg.setAttribute(name, value);
  svg.innerHTML = ICONS[node.getAttribute("name")];
  return svg;
}

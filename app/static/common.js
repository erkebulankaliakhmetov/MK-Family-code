const $ = (s) => document.querySelector(s),
  $$ = (s) => [...document.querySelectorAll(s)];
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const money = (n) => Number(n).toLocaleString("ru-RU") + " ₸";
const art = (name, cls = "") =>
  '<svg class="art ' +
  cls +
  '" aria-hidden="true"><use href="/static/art.svg#' +
  name +
  '"/></svg>';
const paths = {
  pin: "M19 10c0 5-7 12-7 12S5 15 5 10a7 7 0 1114 0ZM15 10a3 3 0 11-6 0 3 3 0 016 0",
  chat: "M21 11a9 9 0 01-13 8L3 21l1.6-5A9 9 0 1121 11ZM8 10h8m-8 4h5",
  menu: "M12 6Q7 3 2 5v15q5-2 10 1 5-3 10-1V5q-5-2-10 1v15",
  user: "M16 8a4 4 0 11-8 0 4 4 0 118 0ZM4 21v-1a8 6 0 0116 0v1",
  plus: "M5 12h14M12 5v14",
  minus: "M5 12h14",
  close: "m6 6 12 12M6 18 18 6",
  arrow: "M4 12h16m-6-6 6 6-6 6",
  chev: "m9 5 7 7-7 7",
  mic: "M9 6a3 3 0 016 0v6a3 3 0 01-6 0ZM5 11v1a7 7 0 0014 0v-1m-7 8v3m-3 0h6",
  cart: "M4 7h16l1 15H3ZM8 10V6a4 4 0 018 0v4",
  send: "M21 3 10 14M21 3l-7 18-4-7-7-4Z",
  paper: "m20 11-9 9a6 6 0 01-8-8l9-9a4 4 0 016 6l-9 9a2 2 0 01-3-3l9-9",
  trash: "M3 6h18M9 6V3h6v3m-10 0 1 15h12l1-15m-9 5v6m4-6v6",
  clock: "M21 12a9 9 0 11-18 0 9 9 0 1118 0Zm-9-5v5l3 2",
  search: "M17 10a7 7 0 11-14 0 7 7 0 1114 0Zm-2 5 6 6",
  refresh: "M4 10a8 8 0 118 10 8 8 0 01-7-4M4 4v6h6",
  chart: "M4 20V8m7 12V3m7 17V12",
  check: "m5 12 5 5L20 6",
  check2: "m1 12 5 5L16 6m-5 9 2 2L23 6",
  stop: "M6 6h12v12H6Z",
  logout: "M9 4H3v16h6m0-8h12l-5-5m5 5-5 5",
};
const icon = (k) =>
  '<svg class="icon" aria-hidden="true" viewBox="0 0 24 24"><path d="' +
  paths[k] +
  '"/></svg>';
const brand = () =>
  '<a class="brand" href="/">' +
  art("logo") +
  "<span>MK Family</span><b>AI</b></a>";
const stamp = (t) =>
  new Date(t).toLocaleTimeString("ru-RU", {
    timeZone: "Asia/Aqtobe",
    hour: "2-digit",
    minute: "2-digit",
  });
async function api(url, body) {
  const r = await fetch(
    url,
    body === undefined
      ? {}
      : {
          method: "POST",
          body: body instanceof Blob ? body : JSON.stringify(body),
          headers: {
            "X-MK": "web",
            ...(body instanceof Blob
              ? {}
              : { "Content-Type": "application/json" }),
          },
        },
  );
  const data = await r.json().catch(() => ({}));
  if (!r.ok)
    throw Object.assign(Error(data.detail || r.status), { status: r.status });
  return data;
}
let toastTimer;
function toast(msg) {
  $("#toast").textContent = msg;
  $("#toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("#toast").hidden = true), 4600);
}

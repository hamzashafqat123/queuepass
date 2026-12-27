"use strict";

const $ = (id) => document.getElementById(id);
const COLOURS = {
  w: ["#c9c1b1", "waiting"],
  a: ["#ff6f5e", "at checkout"],
  f: ["#0e4f4a", "finished"],
  l: ["#8fb3ad", "left the line"],
  s: ["#0b0b0b", "closed the page"],
};
COLOURS.x = COLOURS.s; // lost the place without closing the page; rare enough not to need a colour

for (const [colour, name] of new Set(Object.values(COLOURS))) {
  const item = document.createElement("li");
  const swatch = document.createElement("i");
  swatch.style.background = colour;
  item.append(swatch, name);
  $("legend").append(item);
}

let sliding = false;

async function send(method, path, body) {
  $("notice").textContent = "";
  try {
    const reply = await fetch(path, {
      method,
      headers: { "Content-Type": "application/json" },
      body: body && JSON.stringify(body),
    });
    if (!reply.ok) $("notice").textContent = (await reply.json()).detail;
  } catch {
    $("notice").textContent = "The server did not answer.";
  }
}

function draw(crowd) {
  const canvas = $("line");
  $("empty").hidden = crowd.length > 0;
  canvas.hidden = crowd.length === 0;
  if (!crowd.length) return;
  const scale = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const size = 13;
  const columns = Math.floor(width / size);
  const height = Math.ceil(crowd.length / columns) * size;
  canvas.width = width * scale;
  canvas.height = height * scale;
  canvas.style.height = `${height}px`;
  const pen = canvas.getContext("2d");
  pen.scale(scale, scale);
  for (let i = 0; i < crowd.length; i++) {
    pen.fillStyle = COLOURS[crowd[i]][0];
    pen.fillRect((i % columns) * size, Math.floor(i / columns) * size, size - 2, size - 2);
  }
}

function showFacts(state) {
  const s = state.stats;
  const facts = {
    "Most at checkout at once": state.most_active,
    "Let in by server A, B, C, D": Object.values(state.admitted_by).join(", "),
    "Left": s.left,
    "Went silent in line": s.dropped,
    "Did not show up": s.no_show,
    "Ran out of time": s.expired,
  };
  $("facts").replaceChildren(...Object.entries(facts).map(([name, value]) => {
    const row = document.createElement("div");
    const term = document.createElement("dt");
    const detail = document.createElement("dd");
    term.textContent = name;
    detail.textContent = value.toLocaleString("en");
    row.append(term, detail);
    return row;
  }));
}

function show(state) {
  const s = state.stats;
  for (const name of ["waiting", "active", "finished"]) $(name).textContent = s[name].toLocaleString("en");
  $("of").textContent = s.limit;
  $("fill").style.width = `${Math.min(100, (100 * s.active) / s.limit)}%`;
  if (!sliding) {
    $("limit").value = s.limit;
    $("limit-value").textContent = s.limit;
  }
  $("open").disabled = state.running;
  $("close").disabled = !state.running;
  $("join").href = `/events/${state.event}`;
  draw(state.crowd);
  showFacts(state);
}

async function refresh() {
  try {
    const reply = await fetch("/demo/state");
    if (!reply.ok) throw new Error((await reply.json()).detail);
    show(await reply.json());
  } catch (error) {
    $("notice").textContent = error instanceof TypeError ? "The server did not answer." : error.message;
  }
  setTimeout(refresh, 500);
}

$("open").addEventListener("click", () => {
  $("open").disabled = true;
  send("POST", "/demo/crowd", { buyers: Number($("buyers").value) });
});
$("close").addEventListener("click", () => send("DELETE", "/demo/crowd"));
$("limit").addEventListener("input", () => {
  sliding = true;
  $("limit-value").textContent = $("limit").value;
});
$("limit").addEventListener("change", async () => {
  await send("PUT", "/demo/limit", { limit: Number($("limit").value) });
  sliding = false;
});
refresh();

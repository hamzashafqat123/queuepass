"use strict";

const $ = (id) => document.getElementById(id);
const base = location.pathname.replace(/\/$/, "");
let ticket = null;
let pass = null;
let endsAt = 0;
let poll = 0; // timer of the next heartbeat
let visit = 0; // answers that belong to an earlier visit are ignored

async function call(method, path) {
  const headers = {};
  if (ticket) headers["X-Queue-Ticket"] = ticket;
  if (pass) headers["X-Queue-Pass"] = pass;
  const reply = await fetch(`${base}/${path}`, { method, headers });
  const body = reply.status === 204 ? {} : await reply.json();
  if (!reply.ok) throw Object.assign(new Error(body.detail), { status: reply.status });
  return body;
}

function screen({ title, number = "", detail = "", hint = "", buttons = [] }) {
  $("title").textContent = title;
  $("number").textContent = number;
  $("number").hidden = number === "";
  $("detail").textContent = detail;
  $("hint").textContent = hint;
  for (const id of ["buy", "again", "leave"]) $(id).hidden = !buttons.includes(id);
  $("notice").textContent = "";
}

function about(seconds) {
  if (seconds === null) return "Working out how long this will take.";
  if (seconds < 60) return "Less than a minute to go, at the current pace.";
  return `About ${Math.ceil(seconds / 60)} minutes to go, at the current pace.`;
}

function finish(title, detail, buttons = ["again"]) {
  visit++;
  clearTimeout(poll);
  ticket = pass = null;
  screen({ title, detail, buttons });
}

async function join() {
  const mine = ++visit;
  screen({ title: "Finding your place" });
  try {
    const reply = await call("POST", "join");
    if (mine !== visit) return;
    ticket = reply.ticket;
    heartbeat();
  } catch (error) {
    if (mine !== visit) return;
    $("notice").textContent = "The waiting room is not answering. Trying again.";
    poll = setTimeout(join, 3000 + Math.random() * 4000);
  }
}

async function heartbeat() {
  const mine = visit;
  let wait = 3000 + Math.random() * 4000;
  try {
    const status = await call("POST", "heartbeat");
    if (mine !== visit) return;
    wait = status.poll_after_ms;
    if (status.state === "active") {
      const first = !pass;
      pass = status.checkout_pass;
      endsAt = performance.now() + status.time_left_ms;
      if (first) screen({ title: "It is your turn", number: " ", buttons: ["buy", "leave"] });
      countDown();
    } else {
      screen({
        title: "You are in line",
        number: status.position.toLocaleString("en"),
        detail: about(status.estimated_wait_s),
        hint: "Keep this page open. Refreshing it does not cost you your place.",
        buttons: ["leave"],
      });
    }
  } catch (error) {
    if (mine !== visit) return;
    if (error.status === 410) {
      return pass
        ? finish("Your time is up", "Your slot went to the next buyer.")
        : finish("You lost your place", "We did not hear from this page for too long.");
    }
    $("notice").textContent = "Connection lost. Your place is kept while we try again.";
  }
  poll = setTimeout(heartbeat, wait);
}

function countDown() {
  if (!pass) return;
  const left = Math.max(0, Math.ceil((endsAt - performance.now()) / 1000));
  $("number").textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
  $("detail").textContent = "left to buy your ticket.";
  if (left === 0) finish("Your time is up", "Your slot went to the next buyer.");
}
setInterval(countDown, 500);

$("buy").addEventListener("click", async () => {
  $("buy").disabled = true;
  try {
    const order = await call("POST", "checkout");
    finish(order.message, `You were number ${order.place} in line.`);
  } catch (error) {
    if (error.status === 410) finish("Your time is up", error.message);
    else $("notice").textContent = error.message || "The order did not go through. Try again.";
  }
  $("buy").disabled = false;
});
$("leave").addEventListener("click", async () => {
  try {
    await call("DELETE", "place");
    finish("You left the line", "Your place went to the next buyer.");
  } catch {
    $("notice").textContent = "Could not reach the waiting room. Try again.";
  }
});
$("again").addEventListener("click", join);
join();

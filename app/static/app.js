"use strict";

// A parent signs in, lists their children and follows the ones whose trip is running.
// Every string that comes from the server is written with textContent, never innerHTML.

const COLORS = ["#d64545", "#2f6fdb", "#2b9348", "#9b51e0", "#e08a00"];
const POLL_MS = 10000;
const TOKEN_KEY = "accessToken"; // sessionStorage: cleared when the tab closes

const $ = (id) => document.getElementById(id);
const token = () => sessionStorage.getItem(TOKEN_KEY);

let map = null;
let pollTimer = null;
const children = new Map(); // student id -> { row, statusEl, marker, trail, socket, tripId, color }

function showPanel(signedIn) {
  $("login-panel").hidden = signedIn;
  $("tracker-panel").hidden = !signedIn;
  $("logout").hidden = !signedIn;
  if (signedIn && map === null) {
    map = L.map("map").setView([-19.93, -43.93], 12);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(map);
  }
  if (signedIn) setTimeout(() => map.invalidateSize(), 0);
}

function signOut(message) {
  sessionStorage.removeItem(TOKEN_KEY);
  clearTimeout(pollTimer);
  for (const child of children.values()) {
    closeSocket(child);
    child.marker.remove();
    child.trail.remove();
  }
  children.clear();
  $("children").replaceChildren();
  $("login-error").textContent = message || "";
  showPanel(false);
}

function closeSocket(child) {
  if (child.socket) {
    child.socket.onclose = null;
    child.socket.close();
    child.socket = null;
  }
}

function addChild(student) {
  const color = COLORS[children.size % COLORS.length];
  const swatch = document.createElement("span");
  swatch.className = "swatch";
  swatch.style.background = color;
  const name = document.createElement("span");
  name.textContent = student.name;
  const statusEl = document.createElement("span");
  statusEl.className = "status";
  const row = document.createElement("li");
  row.append(swatch, name, statusEl);
  $("children").append(row);
  const child = {
    id: student.id, row, statusEl, color, socket: null, tripId: null,
    marker: L.circleMarker([0, 0], { radius: 9, color, fillColor: color, fillOpacity: 0.9 }),
    trail: L.polyline([], { color, weight: 3, opacity: 0.6 }).addTo(map),
  };
  children.set(student.id, child);
  return child;
}

function setStatus(child, text) {
  child.statusEl.textContent = text;
}

function onEvent(child, event) {
  if (event.type === "student_status") {
    const labels = { WAITING: "Waiting for pickup", ON_BUS: "On the bus", DROPPED_OFF: "Dropped off at school" };
    setStatus(child, labels[event.status] || event.status);
  } else if (event.type === "location") {
    const point = [event.location.lat, event.location.lon];
    child.marker.setLatLng(point).addTo(map);
    child.trail.addLatLng(point);
    if (child.trail.getLatLngs().length === 1) map.setView(point, 15);
    else if (!map.getBounds().contains(point)) map.panTo(point); // follow a bus that drives off screen
  } else if (event.type === "trip_status" && event.status === "FAILED") {
    setStatus(child, "Tracking lost");
  }
}

function follow(child, tripId) {
  closeSocket(child);
  child.tripId = tripId;
  child.trail.setLatLngs([]);
  child.marker.remove();
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  const url = `${scheme}//${location.host}/trips/${encodeURIComponent(tripId)}/students/` +
    `${encodeURIComponent(child.id)}/location?access_token=${encodeURIComponent(token())}`;
  const socket = new WebSocket(url);
  child.socket = socket;
  socket.onmessage = (message) => onEvent(child, JSON.parse(message.data));
  socket.onclose = (closeEvent) => {
    child.socket = null;
    if (closeEvent.code === 1008) {
      refresh(); // expired token or lost access: refresh() signs out on 401
    } else {
      schedulePoll();
    }
  };
}

function schedulePoll() {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(refresh, POLL_MS);
}

async function refresh() {
  if (!token()) return;
  let response;
  try {
    response = await fetch("/me/students", { headers: { Authorization: `Bearer ${token()}` } });
  } catch {
    schedulePoll();
    return;
  }
  if (response.status === 401) return signOut("Your session expired. Please sign in again.");
  if (!response.ok) return schedulePoll();
  for (const student of await response.json()) {
    const child = children.get(student.id) || addChild(student);
    if (student.active_trip_id && child.tripId !== student.active_trip_id) {
      follow(child, student.active_trip_id);
    } else if (!student.active_trip_id && !child.socket) {
      child.tripId = null;
      setStatus(child, "No trip running");
    }
  }
  schedulePoll();
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("login-error").textContent = "";
  const response = await fetch("/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: $("email").value, password: $("password").value }),
  });
  if (!response.ok) {
    const messages = {
      401: "Invalid email or password.",
      429: "Too many failed attempts. Please wait a few minutes.",
    };
    $("login-error").textContent = messages[response.status] ?? "Sign in failed. Try again shortly.";
    return;
  }
  sessionStorage.setItem(TOKEN_KEY, (await response.json()).access_token);
  $("password").value = "";
  showPanel(true);
  refresh();
});

$("logout").addEventListener("click", () => signOut());

if (token()) {
  showPanel(true);
  refresh();
}

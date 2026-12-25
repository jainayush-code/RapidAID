// One busy minute: 500 position reports a second from 3,200 ambulances, while SOS requests pour in.
// Start it with: python load-tests/run.py
import { SharedArray } from "k6/data";
import exec from "k6/execution";
import http from "k6/http";
import { Counter, Rate, Trend } from "k6/metrics";
import { WebSocket } from "k6/websockets";

const API = "http://api:8000/api/v1";
const SOS = `http://${__ENV.SOS_HOST || "sos"}:8000/api/v1`;
const LIVE = "ws://tracking:8001/ws";
const RATE = Number(__ENV.SOS_PER_SECOND || 50);
const SECONDS = Number(__ENV.SECONDS || 60);
const WARM_UP = 12; // every ambulance is connected before the first SOS
const COOL_DOWN = 8;
const PHONES_PER_VU = 50;
const REPORT_EVERY = 6400; // 3,200 units, so 500 reports a second

const load = (name) =>
  new SharedArray(name, () => JSON.parse(open("/scripts/.people.json"))[name]);
const [drivers, callers, places, staff] = ["drivers", "callers", "places", "staff"].map(load);

const sosTime = new Trend("sos_time", true);
const sosSaved = new Rate("sos_saved");
const freshness = new Trend("map_freshness", true);
const reports = new Counter("position_reports");
const answered = new Counter("position_answers");
const tripSteps = new Rate("trip_steps_ok");
const busyAnswers = new Counter("busy_answers");
const reconnected = new Counter("reconnections");

export const options = {
  discardResponseBodies: false,
  summaryTrendStats: ["med", "p(95)", "p(99)", "max"],
  scenarios: {
    ambulances: {
      executor: "per-vu-iterations",
      vus: drivers.length / PHONES_PER_VU,
      iterations: 1,
      maxDuration: "3m",
      exec: "ambulances",
    },
    sos: {
      executor: "constant-arrival-rate",
      rate: RATE,
      timeUnit: "1s",
      duration: `${SECONDS}s`,
      startTime: `${WARM_UP}s`,
      preAllocatedVUs: 50,
      maxVUs: 300,
      exec: "sos",
    },
    map: {
      executor: "per-vu-iterations",
      vus: 5,
      iterations: 1,
      startTime: `${WARM_UP}s`, // 3,200 phones connecting at once is not a normal minute
      maxDuration: "3m",
      exec: "map",
    },
  },
  thresholds: {
    sos_time: ["p(95)<200"],
    sos_saved: ["rate>0.999"],
    map_freshness: ["p(95)<2000"],
    dropped_iterations: ["count<1"],
  },
};

const headers = (token) => ({
  Authorization: `Bearer ${token}`,
  "Content-Type": "application/json",
  // Everyone here is a different person with their own phone, so nobody shares a connection.
  Connection: "close",
});

export function sos() {
  const n = exec.scenario.iterationInTest;
  const place = places[(n * 7) % places.length];
  const severe = n % 10 === 0;
  const body = {
    latitude: place[0],
    longitude: place[1],
    awake: severe ? "no" : "yes",
    breathing: "yes",
    bleeding: "no",
    kind: ["illness", "injury", "accident", "chest_pain"][n % 4],
  };
  const reply = http.post(`${SOS}/incidents`, JSON.stringify(body), {
    headers: { ...headers(callers[n % callers.length]), "Idempotency-Key": `load-test-key-${n}-0` },
    tags: { name: "sos" },
  });
  sosTime.add(reply.timings.duration);
  sosSaved.add(reply.status === 202);
}

/** One phone: reports its place and accepts every trip. A real trip takes half an hour, so
 * within this minute only one unit in ten finishes and becomes free again. */
function phone(index, endsAt) {
  const token = drivers[index];
  const [latitude, longitude] = places[index];
  const socket = new WebSocket(`${LIVE}/driver`);
  let busy = false;
  let closing = false;
  const report = () => {
    socket.send(JSON.stringify({ latitude, longitude }));
    reports.add(1);
  };

  async function drive() {
    if (busy) return;
    busy = true;
    const ask = async (method, path, body) => {
      const data = body ? JSON.stringify(body) : null;
      for (let tries = 1; ; tries++) {
        const reply = await http.asyncRequest(method, `${API}${path}`, data, {
          headers: headers(token),
          tags: { name: path.replace(/\d+/g, "{id}") },
        });
        if (reply.status < 500 || tries === 5) return reply;
        busyAnswers.add(1);
        await new Promise((resolve) => setTimeout(resolve, 1000)); // the driver taps again
      }
    };
    const trip = (await ask("GET", "/trips/current")).json();
    if (trip && trip.status === "offered") {
      const accepted = await ask("POST", `/trips/${trip.id}/accept`);
      tripSteps.add(accepted.status === 200);
      for (const step of index % 10 ? [] : ["arrive", "depart", "complete"]) {
        const moved = await ask("POST", `/trips/${trip.id}/advance`, { step });
        tripSteps.add(moved.status === 200);
      }
    }
    busy = false;
  }

  let timer;
  socket.onopen = () => {
    socket.send(JSON.stringify({ token }));
    report();
    timer = setInterval(report, REPORT_EVERY);
    setTimeout(() => {
      closing = true;
      clearInterval(timer);
      socket.close();
    }, endsAt - Date.now());
  };
  socket.onmessage = (event) => {
    if (event.data.includes("received")) answered.add(1);
    else drive();
  };
  socket.onclose = () => {
    clearInterval(timer);
    if (closing || endsAt - Date.now() < 2000) return;
    reconnected.add(1); // after a short, uneven wait, like the web app
    setTimeout(() => phone(index, endsAt), 500 + Math.random() * 500);
  };
  socket.onerror = () => {};
}

export function ambulances() {
  const first = exec.scenario.iterationInTest * PHONES_PER_VU;
  const endsAt = Date.now() + (WARM_UP + SECONDS + COOL_DOWN) * 1000;
  for (let n = 0; n < PHONES_PER_VU; n++) {
    // Spread evenly, as real phones are.
    const wait = 500 + (REPORT_EVERY * n) / PHONES_PER_VU + Math.random() * 80;
    setTimeout(() => phone(first + n, endsAt), wait);
  }
}

/** Five control rooms. Freshness is the worst case: how old the picture on the screen was at
 * the moment the next one replaced it. */
export function map() {
  const token = staff[exec.scenario.iterationInTest];
  const socket = new WebSocket(`${LIVE}/live`);
  socket.onopen = () => {
    socket.send(JSON.stringify({ token }));
    setTimeout(() => socket.close(), SECONDS * 1000);
  };
  let last = null;
  socket.onmessage = (event) => {
    // The time of arrival. Decoding the whole picture here would mostly measure this script.
    const now = Date.now();
    const at = Date.parse(event.data.match(/"at":"([^"]+)"/)[1]);
    if (last !== null) freshness.add(now - last);
    last = at;
  };
}

export function handleSummary(data) {
  const values = Object.entries(data.metrics).map(([name, metric]) => [name, metric.values]);
  return { "/scripts/.summary.json": JSON.stringify(Object.fromEntries(values)) };
}

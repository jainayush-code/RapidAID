import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "./App";
import { duration } from "./ResponseReport";
import { SystemStatus } from "./SystemStatus";
import { Updates } from "./Updates";

type Handler = (init: RequestInit) => Response | Promise<Response>;
const TOKEN: Handler = () => Response.json({ access_token: "t" });
const me = (role: string): Handler => {
  return () => Response.json({ id: 1, email: "p@example.com", role, hospital_id: null });
};
const INCIDENT = {
  id: 7,
  status: "requested",
  severity: 1,
  kind: "illness",
  bed_type: "icu",
  latitude: 26.92,
  longitude: 75.79,
  created_at: "2026-12-25T10:00:00Z",
  unit: null,
  hospital: null,
  patient_aboard: false,
  replacing: false,
  diverted: false,
  duplicate_of: null,
  severity_source: "answers",
  severity_sign: null,
};

let calls: { route: string; init: RequestInit }[];

function show(ui: React.ReactNode, routes: Record<string, Handler>) {
  calls = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const route = `${init.method ?? "GET"} ${url.split("?")[0]?.replace("/api/v1", "")}`;
    calls.push({ route, init });
    return (
      routes[route]?.(init) ?? Response.json({ error: { message: "missing" } }, { status: 404 })
    );
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

/** Every live connection the app opens, so a test can speak as the server. */
class FakeSocket {
  static OPEN = 1;
  static all: FakeSocket[] = [];
  readyState = 1;
  sent: unknown[] = [];
  onopen?: () => void;
  onmessage?: (event: { data: string }) => void;
  onclose?: (event: { code: number }) => void;
  constructor(readonly url: string) {
    FakeSocket.all.push(this);
    setTimeout(() => this.onopen?.());
  }
  send(text: string) {
    this.sent.push(JSON.parse(text));
  }
  close(code = 1006) {
    this.readyState = 3;
    this.onclose?.({ code });
  }
  say(message: unknown) {
    act(() => this.onmessage?.({ data: JSON.stringify(message) }));
  }
  static async next(count: number) {
    await waitFor(() => expect(FakeSocket.all.length).toBe(count), { timeout: 3000 });
    const socket = FakeSocket.all[count - 1] as FakeSocket;
    await waitFor(() => expect(socket.sent.length).toBeGreaterThan(0));
    return socket;
  }
}

const LIVE = {
  id: 7,
  severity: 1,
  kind: "illness",
  status: "accepted",
  latitude: 26.92,
  longitude: 75.79,
  waiting_since: "2026-12-25T10:00:00Z",
  created_at: "2026-12-25T10:00:00Z",
  patient_aboard: false,
  unit_id: 3,
  unit: "A-03",
  hospital_id: null,
  hospital: null,
  eta_seconds: 360,
  severity_source: "answers",
  severity_sign: null,
  diverted: false,
  maybe_duplicate_of: null,
};
const PICTURE = {
  at: "2026-12-25T10:01:05Z",
  surge: false,
  units: [
    {
      id: 3,
      registration: "A-03",
      equipment: "advanced",
      status: "busy",
      latitude: 26.95,
      longitude: 75.79,
      seen_seconds_ago: 1,
      incident_id: 7,
    },
  ],
  incidents: [LIVE],
  hospitals: [],
  alerts: [],
};

vi.mock("./CityMap", () => ({ default: () => <p>map</p> }));

beforeEach(() => {
  FakeSocket.all = [];
  vi.stubGlobal("WebSocket", FakeSocket);
  vi.stubGlobal("navigator", { locks: { request: (_: string, work: () => unknown) => work() } });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("asks people without a session to sign in", async () => {
  show(<App />, { "POST /auth/refresh": () => new Response("{}", { status: 401 }) });
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
  expect(screen.getByText(/phone your local emergency number/)).toBeTruthy();
});

test("visitors of a public demo sign in with one click", async () => {
  let signedIn = false;
  show(<App />, {
    "POST /auth/refresh": () => new Response("{}", { status: 401 }),
    "GET /auth/demo": () => Response.json({ password: "shared demo password" }),
    "POST /auth/login": (init) => {
      signedIn = true;
      return TOKEN(init);
    },
    "GET /auth/me": (init) => (signedIn ? me("admin")(init) : new Response("{}", { status: 401 })),
  });
  fireEvent.click(await screen.findByRole("button", { name: "See the control room" }));
  expect(await screen.findByRole("button", { name: "Sign out" })).toBeTruthy();
  const login = calls.find((call) => call.route === "POST /auth/login");
  expect(JSON.parse(String(login?.init.body))).toEqual({
    email: "dispatcher@example.com",
    password: "shared demo password",
  });
});

test("offers a retry when the service cannot be reached", async () => {
  show(<App />, {
    "POST /auth/refresh": () => {
      throw new TypeError("network");
    },
  });
  expect((await screen.findByRole("alert")).textContent).toContain("No connection");
  expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
});

test("a lost reply is retried with the same key", async () => {
  let tries = 0;
  show(<App />, {
    "POST /auth/refresh": TOKEN,
    "GET /auth/me": me("caller"),
    "GET /incidents": () => Response.json({ items: tries > 1 ? [INCIDENT] : [] }),
    "POST /incidents": () => {
      tries += 1;
      if (tries === 1) throw new TypeError("network");
      return Response.json(INCIDENT, { status: 202 });
    },
  });
  const place = await screen.findByLabelText(/Where are you/);
  fireEvent.change(place, { target: { value: "Old Market" } });
  for (const answer of screen.getAllByLabelText("No")) fireEvent.click(answer);
  fireEvent.change(screen.getByLabelText("What happened?"), { target: { value: "illness" } });
  fireEvent.click(screen.getByRole("button", { name: "Send SOS" }));

  expect(await screen.findByText("Finding an ambulance", {}, { timeout: 4000 })).toBeTruthy();
  expect(screen.getByRole("button", { name: /Undo/ })).toBeTruthy();
  const keys = calls
    .filter((call) => call.route === "POST /incidents")
    .map((call) => new Headers(call.init.headers).get("Idempotency-Key"));
  expect(keys).toHaveLength(2);
  expect(keys[0]).toBe(keys[1]);
  expect(keys[0]).toBeTruthy();
});

test("a failed SOS says clearly that no help is coming", async () => {
  const down = () => Response.json({ error: { message: "The service is down" } }, { status: 503 });
  show(<App />, {
    "POST /auth/refresh": TOKEN,
    "GET /auth/me": me("caller"),
    "GET /incidents": () => Response.json({ items: [] }),
    "POST /incidents": down,
  });
  fireEvent.change(await screen.findByLabelText(/Where are you/), {
    target: { value: "Old Market" },
  });
  for (const answer of screen.getAllByLabelText("No")) fireEvent.click(answer);
  fireEvent.change(screen.getByLabelText("What happened?"), { target: { value: "illness" } });
  fireEvent.click(screen.getByRole("button", { name: "Send SOS" }));
  const alert = await screen.findByText("Your request was not sent.", {}, { timeout: 8000 });
  expect(alert.parentElement?.textContent).toContain("Phone your local emergency number now");
}, 12_000);

test("updates show what is new, and reading them clears only those", async () => {
  let unread = 1;
  const item = { id: 9, incident_id: 7, message: "The ambulance has arrived.", read_at: null };
  show(<Updates />, {
    "GET /notifications": () =>
      Response.json({ unread, items: [{ ...item, created_at: "2026-12-25T10:00:00Z" }] }),
    "POST /notifications/read": () => {
      unread = 0;
      return new Response(null, { status: 204 });
    },
  });
  expect(await screen.findByText("Updates (1 new)")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Mark all as read" }));
  expect(await screen.findByText("Updates")).toBeTruthy();
  const sent = calls.find((call) => call.route === "POST /notifications/read");
  expect(sent?.init.body).toBe('{"id":9}');
});

test("durations read naturally", () => {
  expect(duration(null)).toBe("None yet");
  expect(duration(0.75)).toBe("0.8 s");
  expect(duration(59.99)).toBe("60.0 s");
  expect(duration(119.6)).toBe("2 min 0 s");
});

test("a driver can answer an offer only while time is left", async () => {
  const trip = {
    id: 3,
    incident_id: 7,
    status: "offered",
    severity: 1,
    kind: "illness",
    latitude: 26.92,
    longitude: 75.79,
    seconds_to_answer: 0,
    travel_seconds: 480,
    patient_aboard: false,
    hospital: null,
  };
  const unit = {
    registration: "A-1",
    equipment: "basic",
    status: "busy",
    latitude: 1,
    longitude: 1,
  };
  show(<App />, {
    "POST /auth/refresh": TOKEN,
    "GET /auth/me": me("driver"),
    "GET /ambulances/mine": () => Response.json(unit),
    "GET /trips/current": () => Response.json(trip),
    "POST /ambulances/mine/position": () => new Response(null, { status: 204 }),
  });
  const accept = await screen.findByRole("button", { name: "Accept" });
  expect((accept as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText(/About 8 min away/)).toBeTruthy();
  trip.seconds_to_answer = 20;
  await waitFor(() => expect((accept as HTMLButtonElement).disabled).toBe(false), {
    timeout: 3000,
  });
  expect(calls.some((call) => call.route === "POST /ambulances/mine/position")).toBe(true);
});

test("a driver hears of an offer at once, and is told when a trip is taken away", async () => {
  let trip: object | null = null;
  const unit = {
    registration: "A-1",
    equipment: "basic",
    status: "available",
    latitude: 26.9,
    longitude: 75.8,
  };
  show(<App />, {
    "POST /auth/refresh": TOKEN,
    "GET /auth/me": me("driver"),
    "GET /ambulances/mine": () => Response.json(unit),
    "GET /trips/current": () => Response.json(trip),
    "POST /ambulances/mine/position": () => new Response(null, { status: 204 }),
  });
  const socket = await FakeSocket.next(1);
  expect(socket.sent.slice(0, 2)).toEqual([{ token: "t" }, { latitude: 26.9, longitude: 75.8 }]);
  socket.say({ received: true });
  expect(await screen.findByText("Live position is on.")).toBeTruthy();
  trip = { ...LIVE, id: 3, incident_id: 7, seconds_to_answer: null, travel_seconds: 60 };
  socket.say({ trip: "changed" });
  expect(await screen.findByText("Drive to the patient")).toBeTruthy();
  trip = null;
  socket.say({ trip: "changed" });
  expect(await screen.findByText(/That call is no longer yours/)).toBeTruthy();
});

test("the control room says when it is not live, and recovers by itself", async () => {
  show(<App />, {
    "POST /auth/refresh": TOKEN,
    "GET /auth/me": me("dispatcher"),
    "GET /incidents": () => Response.json({ items: [] }),
    "GET /incidents/7/decisions": () => Response.json([]),
    "POST /alerts/5/acknowledge": () => new Response(null, { status: 204 }),
  });
  const first = await FakeSocket.next(1);
  const alert = {
    id: 5,
    incident_id: 7,
    kind: "breakdown",
    created_at: "2026-12-25T10:00:35Z",
    acknowledged_at: null,
  };
  first.say({ ...PICTURE, alerts: [alert] });
  expect(await screen.findByText("Live")).toBeTruthy();
  expect(screen.getByText(/The unit broke down/)).toBeTruthy();
  expect(screen.getByText("for 0:30")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "I am on it" }));
  await waitFor(() =>
    expect(calls.some((call) => call.route === "POST /alerts/5/acknowledge")).toBe(true),
  );

  act(() => first.close());
  expect(await screen.findByText(/Connection lost/)).toBeTruthy();
  expect(screen.getAllByText(/#7/).length).toBeGreaterThan(0); // the old picture stays
  const second = await FakeSocket.next(2);
  second.say(PICTURE);
  expect(await screen.findByText("Live")).toBeTruthy();
  expect(screen.queryByText(/The unit broke down/)).toBeNull();
});

test("surge mode is suggested when cases outnumber free units", async () => {
  show(<App />, {
    "POST /auth/refresh": TOKEN,
    "GET /auth/me": me("dispatcher"),
    "PUT /city/mode": () => Response.json({ surge: true }),
  });
  const socket = await FakeSocket.next(1);
  socket.say(PICTURE);
  expect(await screen.findByText(/served one by one/)).toBeTruthy();
  const waiting = [8, 9].map((id) => ({ ...LIVE, id, status: "requested", unit_id: null }));
  socket.say({ ...PICTURE, incidents: waiting });
  expect(await screen.findByText(/2 cases are waiting for 0 free unit/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Turn on surge mode" }));
  await waitFor(() => expect(calls.some((c) => c.route === "PUT /city/mode")).toBe(true));
  expect(JSON.parse(String(calls.find((c) => c.route === "PUT /city/mode")?.init.body))).toEqual({
    surge: true,
  });
  // The switch shows what the city is really doing, not what was asked for.
  expect(screen.getByText("Surge mode is off.")).toBeTruthy();
  socket.say({ ...PICTURE, surge: true });
  expect(await screen.findByText("Surge mode is on.")).toBeTruthy();
});

test("a dispatcher decides about a possible duplicate, and sees why a case was raised", async () => {
  const second = {
    ...LIVE,
    id: 9,
    status: "requested",
    unit_id: null,
    unit: null,
    severity: 2,
    severity_source: "words",
    severity_sign: "stroke",
    maybe_duplicate_of: 7,
  };
  show(<App />, {
    "POST /auth/refresh": TOKEN,
    "GET /auth/me": me("dispatcher"),
    "POST /incidents/9/duplicate": () => Response.json(INCIDENT),
  });
  const socket = await FakeSocket.next(1);
  socket.say({ ...PICTURE, incidents: [LIVE, second] });
  expect(await screen.findByText("Maybe the same as #7")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /#9/ }));
  expect(screen.getByText(/Raised by words in the note: possible stroke/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Yes, close #9" }));
  await waitFor(() =>
    expect(calls.some((call) => call.route === "POST /incidents/9/duplicate")).toBe(true),
  );
  const sent = calls.find((call) => call.route === "POST /incidents/9/duplicate");
  expect(JSON.parse(String(sent?.init.body))).toEqual({ of: 7 });
});

test("a caller whose request was closed as a duplicate can open it again", async () => {
  let incident = { ...INCIDENT, status: "requested", duplicate_of: null as number | null };
  show(<App />, {
    "POST /auth/refresh": TOKEN,
    "GET /auth/me": me("caller"),
    "GET /incidents": () => Response.json({ items: [incident] }),
    "GET /notifications": () => Response.json({ items: [], unread: 0 }),
    "POST /incidents/7/not-duplicate": () => {
      incident = { ...incident, status: "requested", duplicate_of: null };
      return Response.json(incident);
    },
  });
  expect(await screen.findByRole("heading", { name: "Finding an ambulance" })).toBeTruthy();
  const socket = await FakeSocket.next(1);
  socket.say({ ...PICTURE, incidents: [{ ...LIVE, status: "requested" }] });
  incident = { ...incident, status: "cancelled", duplicate_of: 3 };
  socket.say({ ...PICTURE, incidents: [] });
  fireEvent.click(await screen.findByRole("button", { name: "Mine is a different emergency" }));
  expect(await screen.findByRole("heading", { name: "Finding an ambulance" })).toBeTruthy();
});

test("the choice survives a reload", async () => {
  const linked = { ...INCIDENT, status: "cancelled", duplicate_of: 3 };
  show(<App />, {
    "POST /auth/refresh": TOKEN,
    "GET /auth/me": me("caller"),
    "GET /incidents": () => Response.json({ items: [linked] }),
  });
  expect(await screen.findByRole("button", { name: "Mine is a different emergency" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  expect(await screen.findByRole("heading", { name: "Get help" })).toBeTruthy();
});

test("two strategies are compared on the same day", async () => {
  const summary = {
    average: 12,
    p90: 25,
    longest: 50,
    p1_average: 11,
    p1_p90: 20,
    minor_average: 17,
    p1_advanced_in_time: 40,
  };
  const names = ["nearest_first", "priority_aware", "batch_optimal"];
  let seeds: string[] = [];
  show(<App />, {
    "POST /auth/refresh": TOKEN,
    "GET /auth/me": me("dispatcher"),
    "GET /simulations/day": () => {
      seeds = [...seeds, "played"];
      return Response.json({
        scenario: "major_accident",
        seed: seeds.length,
        incidents: 160,
        minutes: [0, 10, 20, 30],
        results: names.map((strategy, n) => ({
          strategy,
          summary: { ...summary, average: 12 + n },
          reached: [0, 40, 70, 90],
        })),
      });
    },
  });
  fireEvent.click(await screen.findByRole("button", { name: "Compare strategies" }));
  expect(await screen.findByText("12.0 min")).toBeTruthy();
  expect(screen.getByText("14.0 min")).toBeTruthy();
  expect(screen.queryByText("13.0 min")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Play another day" }));
  expect(await screen.findByText(/Day 2: 160 patients/)).toBeTruthy();
});

test("an expired live connection signs in again first", async () => {
  let refreshes = 0;
  show(<App />, {
    "POST /auth/refresh": () => {
      refreshes += 1;
      return Response.json({ access_token: `t${refreshes}` });
    },
    "GET /auth/me": me("dispatcher"),
    "GET /incidents": () => Response.json({ items: [] }),
  });
  const first = await FakeSocket.next(1);
  act(() => first.close(4401));
  const second = await FakeSocket.next(2);
  expect(second.sent[0]).toEqual({ token: "t2" });
});

test("a caller sees arrival time, and is told honestly when the signal is lost", async () => {
  const incident = { ...INCIDENT, status: "accepted", unit: "A-03" };
  show(<App />, {
    "POST /auth/refresh": TOKEN,
    "GET /auth/me": me("caller"),
    "GET /incidents": () => Response.json({ items: [incident] }),
  });
  const socket = await FakeSocket.next(1);
  socket.say(PICTURE);
  expect(await screen.findByText("6 min")).toBeTruthy();
  const silent = { ...PICTURE.units[0], seen_seconds_ago: 45 };
  socket.say({ ...PICTURE, units: [silent] });
  expect(await screen.findByText(/No signal from the ambulance for 45 seconds/)).toBeTruthy();
  expect(screen.queryByText("6 min")).toBeNull();
});

test("an ended session returns to sign in", async () => {
  let refreshes = 0;
  show(<App />, {
    "POST /auth/refresh": (init) => {
      refreshes += 1;
      return refreshes === 1 ? TOKEN(init) : new Response("{}", { status: 401 });
    },
    "GET /auth/me": me("admin"),
    "GET /admin/users": () => new Response("{}", { status: 401 }),
  });
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
});

test("system status names the part that is down", async () => {
  show(<SystemStatus />, {
    "GET /health/ready": () =>
      Response.json({ status: "unavailable", database: "down", redis: "up" }, { status: 503 }),
  });
  expect(await screen.findByText("New requests cannot be saved")).toBeTruthy();
  expect(screen.getByText("Down")).toBeTruthy();
});

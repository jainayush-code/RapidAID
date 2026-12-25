import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "./App";
import { SystemStatus } from "./SystemStatus";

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

beforeEach(() => {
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

test("an ended session returns to sign in", async () => {
  let refreshes = 0;
  show(<App />, {
    "POST /auth/refresh": (init) => {
      refreshes += 1;
      return refreshes === 1 ? TOKEN(init) : new Response("{}", { status: 401 });
    },
    "GET /auth/me": me("dispatcher"),
    "GET /incidents": () => new Response("{}", { status: 401 }),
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

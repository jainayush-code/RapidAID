import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { type Browser, expect, type Page, test } from "@playwright/test";

const PASSWORD = process.env.SEED_PASSWORD ?? "local-only-password";
const DRIVERS = ["driver3", "driver6", "driver9", "driver12", "driver15", "driver18"];
const PHONE = { width: 390, height: 844 };
const DESK = { width: 1440, height: 900 };

function compose(...command: string[]) {
  const cwd = process.env.COMPOSE_DIR ?? "..";
  execFileSync("docker", ["compose", ...command], { cwd, stdio: "ignore" });
}

/** Each person gets a separate browser, as they would in real life. */
async function open(browser: Browser, viewport = PHONE): Promise<Page> {
  const context = await browser.newContext({ viewport });
  // OpenStreetMap's free servers are for people looking at maps, not for test runs.
  await context.route("https://tile.openstreetmap.org/**", (route) => route.abort());
  const page = await context.newPage();
  await page.goto("/");
  return page;
}

async function signIn(browser: Browser, name: string, viewport = PHONE): Promise<Page> {
  const page = await open(browser, viewport);
  await page.getByLabel("Email").fill(`${name}@example.com`);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
  return page;
}

async function newCaller(browser: Browser): Promise<Page> {
  const page = await open(browser);
  await page.getByRole("button", { name: "Create a caller account" }).click();
  await page.getByLabel("Email").fill(`caller-${randomUUID()}@example.com`);
  await page.getByLabel("Password").fill("a long enough password");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Get help" })).toBeVisible();
  return page;
}

async function sendSos(page: Page, note = "") {
  await page.getByLabel(/Where are you/).selectOption("Central Station");
  for (const [question, answer] of [
    ["Is the person awake?", "No"],
    ["Are they breathing normally?", "Yes"],
    ["Is there heavy bleeding?", "No"],
  ] as const) {
    const group = page.getByRole("group", { name: question });
    await group.getByText(answer, { exact: true }).click();
  }
  await page.getByLabel("What happened?").selectOption("Sudden illness");
  await page.getByLabel(/Anything the crew/).fill(note);
  await page.getByRole("button", { name: "Send SOS" }).click();
}

async function goOnline(page: Page) {
  await page.getByRole("button", { name: "Go online" }).click();
  await expect(page.getByRole("heading", { name: "You are online" })).toBeVisible();
}

async function goOffline(page: Page) {
  await page.getByRole("button", { name: "Go offline" }).click();
  await expect(page.getByRole("heading", { name: "You are offline" })).toBeVisible();
}

// Signing in before every test would run into the limit on password guessing.
const signedIn = new Map<string, { Authorization: string }>();

/** A test that stopped halfway must not change what the next one sees. */
test.beforeEach(async ({ request }) => {
  const as = async (name: string) => {
    const known = signedIn.get(name);
    if (known) return known;
    const data = { email: `${name}@example.com`, password: PASSWORD };
    const reply = await request.post("/api/v1/auth/login", { data });
    const headers = { Authorization: `Bearer ${(await reply.json()).access_token}` };
    signedIn.set(name, headers);
    return headers;
  };
  const headers = await as("dispatcher");
  await request.put("/api/v1/city/mode", { headers, data: { surge: false } });
  const open = await (await request.get("/api/v1/incidents?limit=100", { headers })).json();
  for (const { id, status } of open.items) {
    if (["completed", "cancelled"].includes(status)) continue;
    await request.post(`/api/v1/incidents/${id}/cancel`, { headers });
  }
  for (const name of DRIVERS) {
    const data = { online: false, latitude: 26.91, longitude: 75.79 };
    await request.patch("/api/v1/ambulances/mine", { headers: await as(name), data });
  }
});

test("a full trip, seen by everyone involved", async ({ browser }) => {
  const hospital = await signIn(browser, "hospital", { width: 1024, height: 768 });
  const icu = hospital.getByLabel("ICU");
  const before = (await icu.inputValue()) === "3" ? "4" : "3"; // always a change to save
  await icu.fill(before);
  await hospital.getByRole("button", { name: "Save" }).nth(2).click();
  await expect(hospital.getByRole("button", { name: "Save" }).nth(2)).toBeDisabled();

  const driver = await signIn(browser, "driver3"); // an advanced unit, right for a P1
  await goOnline(driver);
  const caller = await newCaller(browser);
  const note = `note ${randomUUID()}`;
  await sendSos(caller, note);
  await expect(caller.getByRole("heading", { name: "Finding an ambulance" })).toBeVisible();
  await expect(caller.getByRole("definition").getByText("A-03")).toBeVisible();

  await driver.getByRole("button", { name: "Accept" }).click();
  await expect(caller.getByRole("heading", { name: "An ambulance is on the way" })).toBeVisible();
  await driver.getByRole("button", { name: "Read medical note" }).click();
  await expect(driver.getByText(note)).toBeVisible();

  const patient = hospital.getByRole("listitem").filter({ hasText: "ICU bed held" });
  await expect(patient.first()).toBeVisible();
  await expect(icu).toHaveValue(String(Number(before) - 1));

  const dispatcher = await signIn(browser, "dispatcher", DESK);
  await expect(dispatcher.getByText("Advanced unit, close enough for a P1")).toBeVisible();

  // A reload must not lose the trip, for the driver or the caller.
  await Promise.all([driver.reload(), caller.reload()]);
  await driver.getByRole("button", { name: "I have arrived" }).click();
  await expect(caller.getByRole("heading", { name: "The ambulance has arrived" })).toBeVisible();
  await driver.getByRole("button", { name: "Leave for hospital" }).click();
  await expect(caller.getByRole("heading", { name: "On the way to hospital" })).toBeVisible();
  await expect(caller.getByRole("button", { name: "Cancel request" })).toBeHidden();
  await driver.getByRole("button", { name: "Patient handed over" }).click();
  await expect(caller.getByRole("heading", { name: "Arrived at hospital" })).toBeVisible();
  await expect(driver.getByRole("heading", { name: "You are online" })).toBeVisible();

  // Notifications and reports arrive through Kafka, a moment later.
  await expect(caller.getByText("Arrived at hospital. (new)")).toBeVisible();
  await expect(hospital.getByText("The ICU patient has been handed over.").first()).toBeVisible();
  await caller.getByRole("button", { name: "Mark all as read" }).click();
  await expect(caller.getByRole("heading", { name: "Updates", exact: true })).toBeVisible();
  await dispatcher.reload();
  await expect(dispatcher.getByRole("columnheader", { name: "First offer" })).toBeVisible();

  await caller.getByRole("button", { name: "Close" }).click();
  await expect(caller.getByRole("heading", { name: "Get help" })).toBeVisible();
  await goOffline(driver);
});

test("reject passes the call on, and cancel stops it", async ({ browser }) => {
  const [first, second] = [await signIn(browser, "driver6"), await signIn(browser, "driver9")];
  await goOnline(first);
  const caller = await newCaller(browser);
  await sendSos(caller);
  await expect(first.getByRole("button", { name: "Reject" })).toBeVisible();
  await goOnline(second);
  await first.getByRole("button", { name: "Reject" }).click();
  await second.getByRole("button", { name: "Accept" }).click();
  await expect(caller.getByRole("definition").getByText("A-09")).toBeVisible();

  await caller.getByRole("button", { name: "Cancel request" }).click();
  await caller.getByRole("button", { name: "Yes, cancel" }).click();
  await expect(caller.getByRole("heading", { name: "Request cancelled" })).toBeVisible();
  await expect(second.getByRole("heading", { name: "You are online" })).toBeVisible();
  await goOffline(first);
  await goOffline(second);
});

test("a breakdown mid-trip brings a replacement", async ({ browser }) => {
  const [first, second] = [await signIn(browser, "driver12"), await signIn(browser, "driver15")];
  await goOnline(first);
  const caller = await newCaller(browser);
  const dispatcher = await signIn(browser, "dispatcher", DESK);
  await sendSos(caller);
  await first.getByRole("button", { name: "Accept" }).click();
  await expect(caller.getByText("until it reaches you")).toBeVisible();
  await first.getByRole("button", { name: "I have arrived" }).click();
  await first.getByRole("button", { name: "Leave for hospital" }).click();
  await expect(first.getByText(/km left/)).toBeVisible();

  await first.getByRole("button", { name: "Report a breakdown" }).click();
  await first.getByRole("button", { name: "I cannot go on" }).click();
  await expect(first.getByRole("heading", { name: "You are offline" })).toBeVisible();
  await expect(caller.getByText(/Stay inside: another one is coming/)).toBeVisible();
  await expect(caller.getByRole("button", { name: "Cancel request" })).toBeHidden();
  await expect(dispatcher.getByText(/The unit broke down/).first()).toBeVisible();

  // The patient is waiting, so the offer appears at once instead of "You are online".
  await second.getByRole("button", { name: "Go online" }).click();
  await second.getByRole("button", { name: "Accept" }).click();
  await expect(second.getByText(/inside another ambulance that has stopped/)).toBeVisible();
  await expect(caller.getByRole("definition").getByText("A-15")).toBeVisible();
  await expect(dispatcher.getByText(/The unit broke down/)).toHaveCount(0);
  for (const name of ["I have arrived", "Leave for hospital", "Patient handed over"]) {
    await second.getByRole("button", { name }).click();
  }
  await expect(caller.getByRole("heading", { name: "Arrived at hospital" })).toBeVisible();
  await goOffline(second);
});

test("every screen recovers when live tracking restarts", async ({ browser }) => {
  const driver = await signIn(browser, "driver18");
  await goOnline(driver);
  const caller = await newCaller(browser);
  const dispatcher = await signIn(browser, "dispatcher", DESK);
  await expect(dispatcher.getByText("Live", { exact: true })).toBeVisible();

  compose("stop", "tracking");
  await expect(dispatcher.getByText(/Connection lost/)).toBeVisible();
  await sendSos(caller); // an SOS must not need the live map
  await driver.getByRole("button", { name: "Accept" }).click();
  await expect(caller.getByRole("heading", { name: "An ambulance is on the way" })).toBeVisible();
  await expect(caller.getByText(/Live updates paused/)).toBeVisible();

  compose("start", "tracking");
  await expect(dispatcher.getByText("Live", { exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(caller.getByText("until it reaches you")).toBeVisible();
  await expect(driver.getByText(/km left/)).toBeVisible();

  // The dispatcher takes the unit off the trip, and its driver is told.
  const queue = dispatcher.getByRole("listitem").getByRole("button", { name: /^P1 #/ });
  await queue.last().click(); // the newest P1, in case others are open
  await dispatcher.getByRole("button", { name: "Replace this unit" }).click();
  await dispatcher.getByLabel(/Why replace/).fill("Road is closed");
  await dispatcher.getByRole("button", { name: "Replace", exact: true }).click();
  await expect(driver.getByText(/That call is no longer yours/)).toBeVisible();
  await expect(caller.getByRole("heading", { name: "Sending another ambulance" })).toBeVisible();
  await caller.getByRole("button", { name: "Cancel request" }).click();
  await caller.getByRole("button", { name: "Yes, cancel" }).click();
  await expect(caller.getByRole("heading", { name: "Request cancelled" })).toBeVisible();
  await goOffline(driver);
});

test("an admin adds a hospital, its staff, a driver and a unit", async ({ browser }) => {
  const admin = await signIn(browser, "admin", { width: 1280, height: 800 });
  const id = randomUUID().slice(0, 8);
  const tab = (name: string) => admin.getByRole("button", { name, exact: true }).click();
  const add = () => admin.getByRole("button", { name: "Add", exact: true }).click();

  await tab("Hospitals");
  await admin.getByLabel("Name").fill(`Test ${id}`);
  await admin.getByLabel("Latitude").fill("26.95");
  await admin.getByLabel("Longitude").fill("75.8");
  await add();
  await expect(admin.getByRole("cell", { name: `Test ${id}` })).toBeVisible();

  await tab("Users");
  await admin.getByLabel("Email").fill(`staff-${id}@example.com`);
  await admin.getByLabel("Password").fill(PASSWORD);
  await admin.getByLabel("Role").selectOption("Hospital staff");
  await admin.getByLabel("Hospital", { exact: true }).selectOption(`Test ${id}`);
  await add();
  await expect(admin.getByRole("cell", { name: `staff-${id}@example.com` })).toBeVisible();
  await admin.getByLabel("Email").fill(`driver-${id}@example.com`);
  await admin.getByLabel("Role").selectOption("Driver");
  await add();
  await expect(admin.getByRole("cell", { name: `driver-${id}@example.com` })).toBeVisible();

  await tab("Ambulances");
  await admin.getByLabel("Registration").fill(`T-${id}`);
  await admin.getByLabel("Equipment").selectOption("Basic");
  await admin.getByLabel(/^Driver/).selectOption(`driver-${id}@example.com`);
  await add();
  await expect(admin.getByRole("cell", { name: `T-${id}` })).toBeVisible();

  await tab("Audit log");
  await expect(admin.getByRole("cell", { name: "ambulance.created" }).first()).toBeVisible();
  await signIn(browser, `staff-${id}`);
});

test("a dispatcher turns on surge mode and the next cases are matched together", async ({
  browser,
}) => {
  const dispatcher = await signIn(browser, "dispatcher", DESK);
  await dispatcher.getByRole("button", { name: "Turn on surge mode" }).click();
  await expect(dispatcher.getByText("Surge mode is on.")).toBeVisible();

  const callers = [await newCaller(browser), await newCaller(browser)];
  for (const caller of callers) await sendSos(caller);
  await expect(dispatcher.getByText("Waiting 2")).toBeVisible();
  const driver = await signIn(browser, "driver3");
  await goOnline(driver);
  await expect(driver.getByRole("button", { name: "Accept" })).toBeVisible();
  await expect(dispatcher.getByText(/Surge mode: chosen together/).first()).toBeVisible();

  await dispatcher.getByRole("button", { name: "Turn off surge mode" }).click();
  await expect(dispatcher.getByText("Surge mode is off.")).toBeVisible();
});

test("strategies are compared on an invented day", async ({ browser }) => {
  const dispatcher = await signIn(browser, "dispatcher", DESK);
  await dispatcher.getByRole("button", { name: "Compare strategies" }).click();
  await expect(dispatcher.getByText(/^Day 1: \d+ patients/)).toBeVisible({ timeout: 30_000 });
  await dispatcher.getByLabel("Kind of day").selectOption("Ordinary day");
  await dispatcher.getByRole("button", { name: "Play another day" }).click();
  await expect(dispatcher.getByText(/^Day 2: \d+ patients/)).toBeVisible();
  await expect(dispatcher.getByRole("heading", { name: "Results over 50 days" })).toBeVisible();
});

test("two reports of one accident are linked, and a caller can undo it", async ({ browser }) => {
  const dispatcher = await signIn(browser, "dispatcher", DESK);
  const callers = [await newCaller(browser), await newCaller(browser)];
  for (const caller of callers) await sendSos(caller, "Man on the platform is not responding");
  const panel = dispatcher.getByRole("region", { name: "Possible duplicate" });
  await dispatcher
    .getByRole("button", { name: /Maybe the same as/ })
    .first()
    .click();
  await panel.getByRole("button", { name: /^Yes, close/ }).click();
  await expect(dispatcher.getByText("Waiting 1")).toBeVisible();

  const second = callers[1] as Page;
  await second.getByRole("button", { name: "Mine is a different emergency" }).click();
  await expect(second.getByRole("heading", { name: "Finding an ambulance" })).toBeVisible();
  await expect(dispatcher.getByText("Waiting 2")).toBeVisible();
  await expect(dispatcher.getByRole("button", { name: /Maybe the same as/ })).toBeHidden();
});

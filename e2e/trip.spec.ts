import { randomUUID } from "node:crypto";
import { type Browser, expect, type Page, test } from "@playwright/test";

const PASSWORD = process.env.SEED_PASSWORD ?? "local-only-password";
const PHONE = { width: 390, height: 844 };

/** Each person gets a separate browser, as they would in real life. */
async function open(browser: Browser, viewport = PHONE): Promise<Page> {
  const page = await (await browser.newContext({ viewport })).newPage();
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

async function sendSos(page: Page, note: string) {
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
  // An earlier run that stopped halfway may have left this driver online.
  const button = page.getByRole("button", { name: /^Go (online|offline)$/ });
  if ((await button.textContent()) === "Go online") await button.click();
  await expect(page.getByRole("heading", { name: "You are online" })).toBeVisible();
}

async function goOffline(page: Page) {
  await page.getByRole("button", { name: "Go offline" }).click();
  await expect(page.getByRole("heading", { name: "You are offline" })).toBeVisible();
}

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
  await expect(caller.getByText("Finding an ambulance")).toBeVisible();
  await expect(caller.getByText("A-03")).toBeVisible();

  await driver.getByRole("button", { name: "Accept" }).click();
  await expect(caller.getByText("An ambulance is on the way")).toBeVisible();
  await driver.getByRole("button", { name: "Read medical note" }).click();
  await expect(driver.getByText(note)).toBeVisible();

  const patient = hospital.getByRole("listitem").filter({ hasText: "ICU bed held" });
  await expect(patient.first()).toBeVisible();
  await expect(icu).toHaveValue(String(Number(before) - 1));

  const dispatcher = await signIn(browser, "dispatcher", { width: 1280, height: 800 });
  await dispatcher.getByRole("button", { name: "Why this unit?" }).first().click();
  await expect(dispatcher.getByText("Advanced unit, close enough for a P1").first()).toBeVisible();

  // A reload must not lose the trip, for the driver or the caller.
  await Promise.all([driver.reload(), caller.reload()]);
  await driver.getByRole("button", { name: "I have arrived" }).click();
  await expect(caller.getByText("The ambulance has arrived")).toBeVisible();
  await driver.getByRole("button", { name: "Leave for hospital" }).click();
  await expect(caller.getByText("On the way to hospital")).toBeVisible();
  await expect(caller.getByRole("button", { name: "Cancel request" })).toBeHidden();
  await driver.getByRole("button", { name: "Patient handed over" }).click();
  await expect(caller.getByText("Arrived at hospital")).toBeVisible();
  await expect(driver.getByRole("heading", { name: "You are online" })).toBeVisible();

  await caller.getByRole("button", { name: "Close" }).click();
  await expect(caller.getByRole("heading", { name: "Get help" })).toBeVisible();
  await goOffline(driver);
});

test("reject passes the call on, and cancel stops it", async ({ browser }) => {
  const [first, second] = [await signIn(browser, "driver6"), await signIn(browser, "driver9")];
  await goOnline(first);
  const caller = await newCaller(browser);
  await sendSos(caller, "");
  await expect(first.getByRole("button", { name: "Reject" })).toBeVisible();
  await goOnline(second);
  await first.getByRole("button", { name: "Reject" }).click();
  await second.getByRole("button", { name: "Accept" }).click();
  await expect(caller.getByText("A-09")).toBeVisible();

  await caller.getByRole("button", { name: "Cancel request" }).click();
  await caller.getByRole("button", { name: "Yes, cancel" }).click();
  await expect(caller.getByText("Request cancelled")).toBeVisible();
  await expect(second.getByRole("heading", { name: "You are online" })).toBeVisible();
  await goOffline(first);
  await goOffline(second);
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

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { App } from "./App";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function show(reply: () => Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(reply));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App />
    </QueryClientProvider>,
  );
}

test("says when everything is running", async () => {
  show(async () => Response.json({ status: "ready", database: "up", redis: "up" }));
  expect(await screen.findByText("All systems running")).toBeTruthy();
  expect(screen.getByText(/phone your local emergency number/)).toBeTruthy();
});

test("names the part that is down on a 503", async () => {
  show(async () =>
    Response.json({ status: "unavailable", database: "down", redis: "up" }, { status: 503 }),
  );
  expect(await screen.findByText("New requests cannot be saved")).toBeTruthy();
  expect(screen.getByText("Down")).toBeTruthy();
});

test("says when the API cannot be reached", async () => {
  show(async () => {
    throw new TypeError("network");
  });
  expect((await screen.findByRole("alert")).textContent).toContain("Cannot reach the API");
});

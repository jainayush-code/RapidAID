import { expect, test } from "vitest";
import { metresBetween, minutes, moveTowards } from "./geo";

const START = { latitude: 26.91, longitude: 75.79 };
const END = { latitude: 26.92, longitude: 75.79 };

test("distance is right to within one percent", () => {
  expect(metresBetween(START, END)).toBeGreaterThan(1100);
  expect(metresBetween(START, END)).toBeLessThan(1125);
});

test("a drive gets closer by the step and stops exactly at the end", () => {
  const next = moveTowards(START, END, 100);
  expect(metresBetween(START, next)).toBeCloseTo(100, 0);
  expect(moveTowards(next, END, 5000)).toEqual(END);
  expect(moveTowards(END, END, 100)).toEqual(END);
});

test("short waits never read as zero", () => {
  expect(minutes(5)).toBe("1 min");
  expect(minutes(360)).toBe("6 min");
});

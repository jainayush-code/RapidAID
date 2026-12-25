import type { Place } from "./api";

const METRES_PER_DEGREE = 111_320;

export function metresBetween(from: Place, to: Place) {
  const north = (to.latitude - from.latitude) * METRES_PER_DEGREE;
  const shrink = Math.cos((from.latitude * Math.PI) / 180);
  return Math.hypot(north, (to.longitude - from.longitude) * METRES_PER_DEGREE * shrink);
}

/** One step of a straight-line drive. Stops exactly at the end. */
export function moveTowards(from: Place, to: Place, metres: number): Place {
  const left = metresBetween(from, to);
  if (left <= metres) return { latitude: to.latitude, longitude: to.longitude };
  const share = metres / left;
  return {
    latitude: from.latitude + (to.latitude - from.latitude) * share,
    longitude: from.longitude + (to.longitude - from.longitude) * share,
  };
}

export function minutes(seconds: number) {
  return `${Math.max(1, Math.round(seconds / 60))} min`;
}

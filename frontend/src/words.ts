import type { Decision, Incident, LiveAlert, SimulatedDay, Sos, Strategy } from "./api";

export const KIND: Record<Sos["kind"], string> = {
  accident: "Road accident",
  chest_pain: "Chest pain",
  injury: "Injury",
  illness: "Sudden illness",
  transfer: "Planned transfer",
};

export const STATUS: Record<Incident["status"], string> = {
  requested: "Finding a unit",
  offered: "Offer sent to a driver",
  accepted: "Unit on the way",
  at_pickup: "Unit with the patient",
  to_hospital: "Going to hospital",
  completed: "Completed",
  cancelled: "Cancelled",
};

export const BED = { general: "General", trauma: "Trauma", icu: "ICU" } as const;

export function time(value: string) {
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "medium" });
}

export const ALERT: Record<LiveAlert["kind"], string> = {
  p1_not_accepted: "P1 case: no driver has accepted yet",
  no_unit: "No unit found. Asking drivers again who said no",
  signal_lost: "The unit has stopped reporting its position",
  breakdown: "The unit broke down. A replacement is needed",
};

export const OUTCOME: Record<NonNullable<Decision["outcome"]>, string> = {
  offered: "waiting for the driver",
  accepted: "accepted",
  rejected: "driver said no",
  expired: "driver did not answer",
  failed: "replaced during the trip",
  cancelled: "request was cancelled",
  completed: "completed the trip",
};

export const STRATEGY: Record<Strategy, string> = {
  nearest_first: "Nearest first",
  priority_aware: "Priority aware (normal)",
  batch_optimal: "Batch matching (surge)",
};

export const STRATEGY_COLOUR: Record<Strategy, string> = {
  nearest_first: "var(--color-nearest)",
  priority_aware: "var(--color-priority)",
  batch_optimal: "var(--color-batch)",
};

export const SCENARIO: Record<SimulatedDay["scenario"], string> = {
  ordinary_day: "Ordinary day",
  major_accident: "Major accident at 6 pm",
};

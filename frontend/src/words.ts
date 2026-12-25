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
  diverted: "called back for a P1",
};

export const STRATEGY: Record<Strategy, string> = {
  nearest_first: "Nearest first",
  priority_aware: "Priority aware",
  batch_optimal: "Batch matching (surge)",
  with_diversion: "With diversion (normal)",
};

export const STRATEGY_COLOUR: Record<Strategy, string> = {
  nearest_first: "var(--color-nearest)",
  priority_aware: "var(--color-priority)",
  batch_optimal: "var(--color-batch)",
  with_diversion: "var(--color-diversion)",
};

export const SCENARIO: Record<SimulatedDay["scenario"], string> = {
  ordinary_day: "Ordinary day",
  major_accident: "Major accident at 6 pm",
};

export const SIGN: Record<NonNullable<Incident["severity_sign"]>, string> = {
  not_responding: "not responding",
  not_breathing: "trouble breathing",
  choking: "choking",
  severe_bleeding: "heavy bleeding",
  seizure: "seizure",
  chest_pain: "chest pain",
  stroke: "possible stroke",
  head_injury: "head injury",
  serious_injury: "serious injury",
  poisoning: "poisoning or bite",
  pregnancy: "pregnancy",
  sick_baby: "sick baby",
  breathless: "breathless",
  other: "another danger sign",
  none: "no clear sign",
};

/** Who set the severity, when it was not simply the caller's answers. */
export const RAISED_BY: Record<Incident["severity_source"], string | null> = {
  answers: null,
  words: "Raised by words in the note",
  model: "Raised by the language model",
  dispatcher: "Set by a dispatcher",
};

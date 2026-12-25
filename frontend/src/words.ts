import type { Incident, Sos } from "./api";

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

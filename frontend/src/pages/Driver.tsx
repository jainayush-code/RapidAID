import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { ApiError, api, type Place, type Step, type Trip, type Unit } from "../api";
import { Button, Card, Problem, Severity, Stale } from "../ui";
import { KIND } from "../words";

const REPORT_EVERY = 10_000; // the server ignores units silent for 30 seconds
const FALLBACK: Place = { latitude: 26.91, longitude: 75.79 };

export function Driver() {
  const queryClient = useQueryClient();
  const unit = useQuery({
    queryKey: ["unit"],
    queryFn: () => api.get<Unit>("/ambulances/mine"),
    refetchInterval: 2000,
    retry: (count, error) => count < 3 && !(error instanceof ApiError),
  });
  const trip = useQuery({
    queryKey: ["trip"],
    queryFn: () => api.get<Trip | null>("/trips/current"),
    refetchInterval: 1000,
  });

  // A simulated position: it jumps to the patient and the hospital as the trip advances.
  const position = useRef<Place | null>(null);
  if (position.current === null && unit.data) {
    const { latitude, longitude } = unit.data;
    position.current = latitude === null || longitude === null ? FALLBACK : { latitude, longitude };
  }
  const working = unit.data !== undefined && unit.data.status !== "offline";
  useEffect(() => {
    if (!working) return;
    // A missed report is harmless: the next one is seconds away.
    const report = () => api.post("/ambulances/mine/position", position.current).catch(() => {});
    report();
    const timer = setInterval(report, REPORT_EVERY);
    return () => clearInterval(timer);
  }, [working]);

  const refetch = () => queryClient.invalidateQueries();
  const shift = useMutation({
    mutationFn: (online: boolean) =>
      api.patch<Unit>("/ambulances/mine", { online, ...(position.current ?? FALLBACK) }),
    onSettled: refetch,
  });

  if (unit.isPending || trip.isPending) return <p role="status">Loading…</p>;
  if (!unit.data) return <Problem error={unit.error} />;
  return (
    <>
      <Stale failed={unit.isError || trip.isError} />
      {trip.data ? (
        <TripCard
          key={trip.data.id}
          trip={trip.data}
          readAt={trip.dataUpdatedAt}
          onMoved={(place) => {
            position.current = place;
          }}
          onChanged={refetch}
        />
      ) : (
        <Card title={working ? "You are online" : "You are offline"}>
          <p>
            Unit {unit.data.registration}, {unit.data.equipment}.{" "}
            {working
              ? "Waiting for the next call. Keep this screen open so you stay visible."
              : "Go online to receive calls."}
          </p>
          <Problem error={shift.error} />
          <Button
            tone={working ? "plain" : "main"}
            disabled={shift.isPending}
            onClick={() => shift.mutate(!working)}
          >
            {working ? "Go offline" : "Go online"}
          </Button>
        </Card>
      )}
    </>
  );
}

const NEXT: Partial<Record<Trip["status"], { step: Step; button: string; title: string }>> = {
  accepted: { step: "arrive", button: "I have arrived", title: "Drive to the patient" },
  at_pickup: { step: "depart", button: "Leave for hospital", title: "With the patient" },
  to_hospital: { step: "complete", button: "Patient handed over", title: "Drive to hospital" },
};

type TripCardProps = {
  trip: Trip;
  readAt: number;
  onMoved: (place: Place) => void;
  onChanged: () => void;
};

function TripCard({ trip, readAt, onMoved, onChanged }: TripCardProps) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(timer);
  }, []);
  const act = useMutation({
    mutationFn: async (action: "accept" | "reject" | Step) => {
      const url = `/trips/${trip.id}`;
      if (action === "accept" || action === "reject") return api.post(`${url}/${action}`);
      await api.post(`${url}/advance`, { step: action });
      if (action === "arrive") onMoved({ latitude: trip.latitude, longitude: trip.longitude });
      if (action === "complete" && trip.hospital) {
        const { latitude, longitude } = trip.hospital;
        onMoved({ latitude, longitude });
      }
    },
    onSettled: onChanged,
  });
  const note = useMutation({
    mutationFn: () => api.get<{ note: string | null }>(`/incidents/${trip.incident_id}/note`),
  });

  const next = NEXT[trip.status];
  const goal =
    trip.status === "accepted" ? trip : trip.status === "to_hospital" ? trip.hospital : null;
  const minutes =
    trip.travel_seconds === null ? null : Math.max(1, Math.round(trip.travel_seconds / 60));
  const left = Math.max(0, Math.ceil((trip.seconds_to_answer ?? 0) - (now - readAt) / 1000));
  return (
    <Card>
      <p className="flex items-center gap-2 text-lg font-semibold">
        <Severity level={trip.severity} /> {KIND[trip.kind]}
      </p>
      {next ? (
        <h2 className="text-2xl font-bold">{next.title}</h2>
      ) : (
        <h2 className="text-2xl font-bold">
          <span role="timer">{left} s</span>{" "}
          <span className="text-base font-normal text-quiet">left to answer</span>
        </h2>
      )}
      <dl className="grid gap-3">
        <div>
          <dt className="text-sm text-quiet">Patient</dt>
          <dd>
            {minutes !== null && !next && <strong>About {minutes} min away. </strong>}
            {trip.latitude.toFixed(4)}, {trip.longitude.toFixed(4)}
          </dd>
        </div>
        <div>
          <dt className="text-sm text-quiet">Hospital</dt>
          <dd>{trip.hospital?.name ?? "No free bed yet. Still looking."}</dd>
        </div>
      </dl>
      {goal && (
        <a
          className="grid min-h-12 place-items-center rounded-lg border border-line font-semibold"
          href={`https://www.openstreetmap.org/directions?to=${goal.latitude}%2C${goal.longitude}`}
          target="_blank"
          rel="noreferrer"
        >
          Open navigation
        </a>
      )}
      {next &&
        (note.data ? (
          <p className="rounded-lg border border-line p-3">
            {note.data.note ?? "No medical note."}
          </p>
        ) : (
          <Button onClick={() => note.mutate()}>Read medical note</Button>
        ))}
      <Problem error={act.error ?? note.error} />
      {next ? (
        <Button tone="main" disabled={act.isPending} onClick={() => act.mutate(next.step)}>
          {next.button}
        </Button>
      ) : (
        <div className="grid gap-2">
          <Button
            tone="main"
            className="min-h-16 text-xl"
            disabled={act.isPending || left === 0}
            onClick={() => act.mutate("accept")}
          >
            Accept
          </Button>
          <Button disabled={act.isPending || left === 0} onClick={() => act.mutate("reject")}>
            Reject
          </Button>
        </div>
      )}
    </Card>
  );
}

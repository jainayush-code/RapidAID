import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { ApiError, api, type Place, type Step, type Trip, type Unit } from "../api";
import { metresBetween, minutes, moveTowards } from "../geo";
import { useNow, useSocket } from "../live";
import { Button, Card, Problem, Severity, Stale } from "../ui";
import { KIND } from "../words";

const FALLBACK: Place = { latitude: 26.91, longitude: 75.79 };
const REPORT_EVERY = 2000;
const REPORT_WITHOUT_SOCKET = 10_000; // dispatch ignores units silent for 30 seconds
const DEMO_METRES_PER_SECOND = 150; // about 18 times city speed, to keep a demo short

const goalOf = (trip: Trip): Place | null =>
  trip.status === "accepted" ? trip : trip.status === "to_hospital" ? trip.hospital : null;

export function Driver() {
  const queryClient = useQueryClient();
  const refetch = () => {
    queryClient.invalidateQueries({ queryKey: ["unit"] });
    queryClient.invalidateQueries({ queryKey: ["trip"] });
  };
  const [connected, setConnected] = useState(false);
  const unit = useQuery({
    queryKey: ["unit"],
    queryFn: () => api.get<Unit>("/ambulances/mine"),
    refetchInterval: connected ? 10_000 : 2000,
    retry: (count, error) => count < 3 && !(error instanceof ApiError),
  });
  const trip = useQuery({
    queryKey: ["trip"],
    queryFn: () => api.get<Trip | null>("/trips/current"),
    // The gateway says when a trip changes. Asking is only the safety net.
    refetchInterval: connected ? 10_000 : 1500,
  });

  const position = useRef<Place | null>(null);
  if (position.current === null && unit.data) {
    const { latitude, longitude } = unit.data;
    position.current = latitude === null || longitude === null ? FALLBACK : { latitude, longitude };
  }
  const working = unit.data !== undefined && unit.data.status !== "offline";
  const report = useRef(() => {});
  const socket = useSocket(
    working ? "/ws/driver" : null,
    10_000,
    (message) => {
      if ((message as { trip?: string }).trip === "changed") refetch();
    },
    () => {
      report.current(); // appear on the map at once, and find out what was missed
      refetch();
    },
  );
  report.current = () => socket.send(position.current);
  useEffect(() => setConnected(socket.connected), [socket.connected]);
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(() => report.current(), REPORT_EVERY);
    return () => clearInterval(timer);
  }, [working]);
  useEffect(() => {
    if (!working || socket.connected) return;
    // Without the live connection, still tell the API where we are, only less often.
    const tell = () => api.post("/ambulances/mine/position", position.current).catch(() => {});
    tell();
    const timer = setInterval(tell, REPORT_WITHOUT_SOCKET);
    return () => clearInterval(timer);
  }, [working, socket.connected]);

  const [driving, setDriving] = useState(true);
  const goal = trip.data ? goalOf(trip.data) : null;
  const goalKey = goal ? `${goal.latitude},${goal.longitude}` : null;
  const [left, setLeft] = useState<number | null>(null);
  useEffect(() => {
    if (goalKey === null) {
      setLeft(null);
      return;
    }
    const [latitude, longitude] = goalKey.split(",").map(Number) as [number, number];
    const end = { latitude, longitude };
    const step = () => {
      if (!position.current) return;
      if (driving) position.current = moveTowards(position.current, end, DEMO_METRES_PER_SECOND);
      setLeft(metresBetween(position.current, end));
    };
    step();
    const timer = setInterval(step, 1000);
    return () => clearInterval(timer);
  }, [goalKey, driving]);

  // Tell the driver when a trip disappears without them ending it.
  const ended = useRef(false);
  const [lastTrip, setLastTrip] = useState<number | null>(null);
  const [taken, setTaken] = useState(false);
  const current = trip.data?.id ?? null;
  useEffect(() => {
    if (trip.isPending) return;
    if (current !== null) {
      setTaken(false);
      ended.current = false;
    } else if (lastTrip !== null) setTaken(!ended.current);
    setLastTrip(current);
  }, [current, lastTrip, trip.isPending]);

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
          metresLeft={left}
          driving={driving}
          onDriving={setDriving}
          position={position}
          onEnded={() => {
            ended.current = true;
          }}
          onChanged={refetch}
        />
      ) : (
        <Card title={working ? "You are online" : "You are offline"}>
          {taken && (
            <p role="status" className="font-semibold">
              That call is no longer yours. It ran out of time, was cancelled or went to another
              unit.
            </p>
          )}
          <p>
            Unit {unit.data.registration}, {unit.data.equipment}.{" "}
            {working
              ? "Waiting for the next call. Keep this screen open so you stay visible."
              : "Go online to receive calls."}
          </p>
          {working && (
            <p className={socket.connected ? "text-good" : "text-warning"}>
              {socket.connected ? "Live position is on." : "Connecting the live position…"}
            </p>
          )}
          <Problem error={shift.error} />
          <Button
            tone={working ? "plain" : "main"}
            disabled={shift.isPending}
            onClick={() => {
              setTaken(false);
              shift.mutate(!working);
            }}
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
  metresLeft: number | null;
  driving: boolean;
  onDriving: (driving: boolean) => void;
  position: { current: Place | null };
  onEnded: () => void;
  onChanged: () => void;
};

function TripCard(props: TripCardProps) {
  const { trip, readAt, metresLeft, driving, onDriving, position, onEnded, onChanged } = props;
  const now = useNow(250);
  const [broken, setBroken] = useState(false);
  const act = useMutation({
    mutationFn: async (action: "accept" | "reject" | "breakdown" | Step) => {
      const url = `/trips/${trip.id}`;
      if (action === "accept") return api.post(`${url}/accept`);
      if (action === "reject") await api.post(`${url}/reject`);
      else if (action === "breakdown") {
        await api.post(`${url}/breakdown`, position.current ?? FALLBACK);
      } else await api.post(`${url}/advance`, { step: action });
      const goal = goalOf(trip);
      // Pressing "arrived" early in a demo finishes the drive.
      if (goal && (action === "arrive" || action === "complete")) {
        position.current = { latitude: goal.latitude, longitude: goal.longitude };
      }
      if (["reject", "breakdown", "complete"].includes(action)) onEnded();
    },
    onSettled: onChanged,
  });
  const note = useMutation({
    mutationFn: () => api.get<{ note: string | null }>(`/incidents/${trip.incident_id}/note`),
  });

  const next = NEXT[trip.status];
  const goal = goalOf(trip);
  const left = Math.max(0, Math.ceil((trip.seconds_to_answer ?? 0) - (now - readAt) / 1000));
  return (
    <Card>
      {trip.called_back && (
        <p role="alert" className="font-semibold text-critical">
          Change of plan: this patient is in mortal danger and you are close. Another unit will go
          to your last patient.
        </p>
      )}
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
      {trip.patient_aboard && trip.status !== "to_hospital" && (
        <p className="font-semibold text-warning">
          The patient is inside another ambulance that has stopped. Collect them there.
        </p>
      )}
      <dl className="grid gap-3">
        <div>
          <dt className="text-sm text-quiet">Patient</dt>
          <dd>
            {trip.travel_seconds !== null && !next && (
              <strong>About {minutes(trip.travel_seconds)} away. </strong>
            )}
            {trip.latitude.toFixed(4)}, {trip.longitude.toFixed(4)}
          </dd>
        </div>
        <div>
          <dt className="text-sm text-quiet">Hospital</dt>
          <dd>{trip.hospital?.name ?? "No free bed yet. Still looking."}</dd>
        </div>
      </dl>
      {goal && metresLeft !== null && (
        <div className="grid gap-2">
          <p>
            <strong>{(metresLeft / 1000).toFixed(1)} km left.</strong>{" "}
            <span className="text-sm text-quiet">
              Demo driving, in a straight line and sped up.
            </span>
          </p>
          <div className="grid grid-cols-2 gap-2">
            <Button onClick={() => onDriving(!driving)}>{driving ? "Stop" : "Drive on"}</Button>
            <a
              className="grid min-h-12 place-items-center rounded-lg border border-line font-semibold"
              href={`https://www.openstreetmap.org/directions?to=${goal.latitude}%2C${goal.longitude}`}
              target="_blank"
              rel="noreferrer"
            >
              Open navigation
            </a>
          </div>
        </div>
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
        <>
          <Button tone="main" disabled={act.isPending} onClick={() => act.mutate(next.step)}>
            {next.button}
          </Button>
          {broken ? (
            <div className="grid gap-2 rounded-lg border border-line p-3">
              <p>Another ambulance will take over and you will go offline.</p>
              <div className="grid grid-cols-2 gap-2">
                <Button
                  tone="danger"
                  disabled={act.isPending}
                  onClick={() => act.mutate("breakdown")}
                >
                  I cannot go on
                </Button>
                <Button onClick={() => setBroken(false)}>Go back</Button>
              </div>
            </div>
          ) : (
            <Button onClick={() => setBroken(true)}>Report a breakdown</Button>
          )}
        </>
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

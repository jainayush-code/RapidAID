import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { ApiError, api, type Incident, type Place, type Sos } from "../api";
import { Button, Card, Problem, Select, Stale } from "../ui";
import { KIND } from "../words";

const UNDO_SECONDS = 5;
const PLACES: Record<string, Place> = {
  "Central Station": { latitude: 26.92, longitude: 75.788 },
  "Old Market": { latitude: 26.924, longitude: 75.826 },
  "University Gate": { latitude: 26.888, longitude: 75.81 },
  "Lake Road": { latitude: 26.875, longitude: 75.835 },
};
const QUESTIONS = {
  awake: "Is the person awake?",
  breathing: "Are they breathing normally?",
  bleeding: "Is there heavy bleeding?",
} as const;
const ANSWERS = { yes: "Yes", no: "No", not_sure: "Not sure" } as const;

type Answers = Partial<Pick<Sos, keyof typeof QUESTIONS>>;

const isOver = (incident: Incident) => ["completed", "cancelled"].includes(incident.status);

export function Caller() {
  const [watching, setWatching] = useState<number | null>(null);
  const [sentAt, setSentAt] = useState(0);
  const incidents = useQuery({
    queryKey: ["incidents"],
    queryFn: () => api.get<{ items: Incident[] }>("/incidents?limit=1"),
    refetchInterval: 2000,
  });
  const latest = incidents.data?.items[0];

  useEffect(() => {
    // Found again after a reload, so a caller never loses sight of their request.
    if (latest && !isOver(latest)) setWatching(latest.id);
  }, [latest]);

  if (incidents.isPending) return <p role="status">Loading…</p>;
  if (latest && (!isOver(latest) || latest.id === watching)) {
    return (
      <>
        <Stale failed={incidents.isError} />
        <Tracking incident={latest} sentAt={sentAt} onClose={() => setWatching(null)} />
      </>
    );
  }
  return <SosForm onSent={() => setSentAt(Date.now())} />;
}

function SosForm({ onSent }: { onSent: () => void }) {
  const queryClient = useQueryClient();
  const [place, setPlace] = useState("");
  const [answers, setAnswers] = useState<Answers>({});
  const [kind, setKind] = useState("");
  const [note, setNote] = useState("");
  const attempt = useRef({ body: "", key: "" });

  const send = useMutation({
    mutationFn: (body: Sos) => {
      // The same request keeps its key, so pressing SOS again after a lost reply cannot
      // create a second incident.
      const text = JSON.stringify(body);
      if (attempt.current.body !== text) attempt.current = { body: text, key: crypto.randomUUID() };
      return api.post<Incident>("/incidents", body, { "Idempotency-Key": attempt.current.key });
    },
    retry: (count, error) => count < 4 && !(error instanceof ApiError && error.status < 500),
    retryDelay: 1000,
    onSuccess: (incident) => {
      attempt.current = { body: "", key: "" };
      onSent();
      queryClient.setQueryData(["incidents"], { items: [incident] });
    },
  });

  return (
    <Card title="Get help">
      <form
        className="grid gap-5"
        onSubmit={(event) => {
          event.preventDefault();
          const where = PLACES[place];
          if (!where) return;
          const all = { ...answers, kind } as Pick<Sos, keyof typeof QUESTIONS | "kind">;
          send.mutate({ ...where, ...all, note: note.trim() || null });
        }}
      >
        <Select
          label="Where are you? (places in the demo city)"
          value={place}
          onChange={setPlace}
          options={Object.fromEntries(Object.keys(PLACES).map((name) => [name, name]))}
        />
        {Object.entries(QUESTIONS).map(([name, question]) => (
          <fieldset key={name}>
            <legend className="mb-1">{question}</legend>
            <div className="grid grid-cols-3 gap-2">
              {Object.entries(ANSWERS).map(([value, text]) => (
                <label
                  key={value}
                  className="grid min-h-12 cursor-pointer place-items-center rounded-lg border border-line font-semibold has-checked:bg-ink has-checked:text-white has-focus-visible:outline-2 has-focus-visible:outline-action"
                >
                  <input
                    type="radio"
                    name={name}
                    required
                    className="sr-only"
                    checked={answers[name as keyof Answers] === value}
                    onChange={() => setAnswers({ ...answers, [name]: value })}
                  />
                  {text}
                </label>
              ))}
            </div>
          </fieldset>
        ))}
        <Select label="What happened?" value={kind} onChange={setKind} options={KIND} />
        <label className="grid gap-1">
          Anything the crew should know? (optional)
          <textarea
            maxLength={500}
            rows={2}
            value={note}
            onChange={(event) => setNote(event.target.value)}
            className="rounded-lg border border-line bg-white p-3"
          />
        </label>
        <Problem error={send.error} />
        <Button type="submit" tone="danger" className="min-h-24 text-2xl" disabled={send.isPending}>
          {send.isPending ? "Sending…" : "Send SOS"}
        </Button>
      </form>
    </Card>
  );
}

function explain(incident: Incident): [string, string] {
  switch (incident.status) {
    case "requested":
    case "offered":
      return ["Finding an ambulance", "Your request is saved. Keep this screen open."];
    case "accepted":
      return ["An ambulance is on the way", "Stay with the person if it is safe."];
    case "at_pickup":
      return ["The ambulance has arrived", "The crew is with you."];
    case "to_hospital":
      return ["On the way to hospital", "The hospital knows you are coming."];
    case "completed":
      return ["Arrived at hospital", "This request is finished."];
    case "cancelled":
      return ["Request cancelled", "No ambulance is coming."];
  }
}

type TrackingProps = { incident: Incident; sentAt: number; onClose: () => void };

function Tracking({ incident, sentAt, onClose }: TrackingProps) {
  const queryClient = useQueryClient();
  const [now, setNow] = useState(Date.now());
  const [sure, setSure] = useState(false);
  const cancel = useMutation({
    mutationFn: () => api.post<Incident>(`/incidents/${incident.id}/cancel`),
    onSuccess: (updated) => queryClient.setQueryData(["incidents"], { items: [updated] }),
  });
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(timer);
  }, []);

  const [title, detail] = explain(incident);
  const undo = Math.ceil(UNDO_SECONDS - (now - sentAt) / 1000);
  const canCancel = !isOver(incident) && incident.status !== "to_hospital";

  return (
    <Card>
      <div role="status">
        <h2 className="text-2xl font-bold">{title}</h2>
        <p className="mt-1 text-quiet">{detail}</p>
      </div>
      <dl className="grid gap-3">
        {incident.unit && (
          <div>
            <dt className="text-sm text-quiet">Ambulance</dt>
            <dd className="font-semibold">{incident.unit}</dd>
          </div>
        )}
        {incident.hospital && (
          <div>
            <dt className="text-sm text-quiet">Hospital, with a bed held for you</dt>
            <dd className="font-semibold">{incident.hospital}</dd>
          </div>
        )}
      </dl>
      <Problem error={cancel.error} />
      {isOver(incident) && <Button onClick={onClose}>Close</Button>}
      {canCancel && undo > 0 && (
        <Button onClick={() => cancel.mutate()} disabled={cancel.isPending}>
          Undo ({undo})
        </Button>
      )}
      {canCancel &&
        undo <= 0 &&
        (sure ? (
          <div className="grid grid-cols-2 gap-2">
            <Button tone="danger" onClick={() => cancel.mutate()} disabled={cancel.isPending}>
              Yes, cancel
            </Button>
            <Button onClick={() => setSure(false)}>Keep it</Button>
          </div>
        ) : (
          <Button onClick={() => setSure(true)}>Cancel request</Button>
        ))}
    </Card>
  );
}

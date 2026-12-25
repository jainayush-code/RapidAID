import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  api,
  type Decision,
  type Incident,
  type LiveAlert,
  type LiveIncident,
  type LivePicture,
} from "../api";
import { minutes } from "../geo";
import { LiveMap } from "../LiveMap";
import { useLivePicture, useNow } from "../live";
import { ResponseReport } from "../ResponseReport";
import { Button, Card, Field, Problem, Select, Severity } from "../ui";
import { ALERT, KIND, OUTCOME, RAISED_BY, SIGN, STATUS, time } from "../words";
import { Comparison } from "./Comparison";

function clock(from: string, to: string) {
  const seconds = Math.max(0, Math.floor((Date.parse(to) - Date.parse(from)) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

export function ControlRoom() {
  const [comparing, setComparing] = useState(false);
  return (
    <>
      <nav className="flex flex-wrap gap-2" aria-label="Control room sections">
        <Button
          tone={comparing ? "plain" : "main"}
          aria-current={comparing ? undefined : "page"}
          onClick={() => setComparing(false)}
        >
          Live city
        </Button>
        <Button
          tone={comparing ? "main" : "plain"}
          aria-current={comparing ? "page" : undefined}
          onClick={() => setComparing(true)}
        >
          Compare strategies
        </Button>
      </nav>
      {comparing ? <Comparison /> : <LiveCity />}
    </>
  );
}

function LiveCity() {
  const { picture, connected } = useLivePicture();
  const [chosen, setChosen] = useState<number | null>(null);
  if (!picture) return <p role="status">Connecting to the live city…</p>;

  const incidents = picture.incidents;
  const selected = incidents.find((one) => one.id === chosen) ?? incidents[0] ?? null;
  return (
    <>
      <Summary picture={picture} connected={connected} />
      <Surge picture={picture} />
      <Alerts alerts={picture.alerts} at={picture.at} onOpen={setChosen} />
      <div className="grid items-start gap-5 lg:grid-cols-[17rem_1fr_20rem]">
        <Card title={`Incident queue (${incidents.length})`}>
          {incidents.length === 0 && <p className="text-quiet">Nothing is open.</p>}
          <ul className="grid gap-2">
            {incidents.map((incident) => (
              <li key={incident.id}>
                <QueueItem
                  incident={incident}
                  at={picture.at}
                  selected={incident.id === selected?.id}
                  onSelect={() => setChosen(incident.id)}
                />
              </li>
            ))}
          </ul>
        </Card>
        <section
          aria-label="Live map"
          className="self-start rounded-lg border border-line bg-white p-2"
        >
          <div className="h-96 lg:h-[34rem]">
            <LiveMap picture={picture} selected={selected?.id} onSelect={setChosen} />
          </div>
          <p className="px-2 pt-2 text-sm text-quiet">
            Green dot: free unit. Blue label: unit on a trip. Grey: no signal. Red label: P1 case.
            H: hospital. The dashed line shows direction, not the road.
          </p>
        </section>
        {selected ? (
          <Details key={selected.id} incident={selected} onOpen={setChosen} />
        ) : (
          <Card title="Details">
            <p className="text-quiet">Choose an incident to see it here.</p>
          </Card>
        )}
      </div>
      <ResponseReport />
      <Finished />
    </>
  );
}

function Summary({ picture, connected }: { picture: LivePicture; connected: boolean }) {
  const now = useNow(1000);
  const [received, setReceived] = useState({ at: picture.at, when: now });
  if (received.at !== picture.at) setReceived({ at: picture.at, when: Date.now() });
  const waiting = picture.incidents.filter((one) => ["requested", "offered"].includes(one.status));
  const free = picture.units.filter((unit) => unit.status === "available");
  const reachable = free.filter((unit) => unit.seen_seconds_ago <= 30);
  return (
    <section
      aria-label="Summary"
      className="flex flex-wrap items-center gap-x-8 gap-y-2 rounded-lg border border-line bg-white px-5 py-3"
    >
      <strong>Waiting {waiting.length}</strong>
      <strong>On a trip {picture.incidents.length - waiting.length}</strong>
      <strong>Free units {reachable.length}</strong>
      {connected ? (
        <span role="status" className="ml-auto text-good">
          Live
        </span>
      ) : (
        <span role="status" className="ml-auto font-semibold text-warning">
          Connection lost. Showing the city as it was{" "}
          {Math.max(1, Math.round((now - received.when) / 1000))} seconds ago. Reconnecting…
        </span>
      )}
    </section>
  );
}

function Surge({ picture }: { picture: LivePicture }) {
  const change = useMutation({
    mutationFn: (surge: boolean) => api.put("/city/mode", { surge }),
  });
  const waiting = picture.incidents.filter((one) => one.status === "requested").length;
  const free = picture.units.filter(
    (unit) => unit.status === "available" && unit.seen_seconds_ago <= 30,
  ).length;
  const suggested = !picture.surge && waiting > 1 && waiting > free;
  return (
    <section
      aria-label="Surge mode"
      className={`flex flex-wrap items-center gap-x-4 gap-y-2 rounded-lg border bg-white px-5 py-3 ${picture.surge || suggested ? "border-warning" : "border-line"}`}
    >
      <p className="min-w-0 flex-1">
        <strong>Surge mode is {picture.surge ? "on" : "off"}.</strong>{" "}
        {picture.surge
          ? "All waiting cases are matched together, P1 first."
          : suggested
            ? `${waiting} cases are waiting for ${free} free unit(s). Surge mode shares units out better.`
            : "Cases are served one by one. Turn it on when many wait at once."}
      </p>
      <Problem error={change.error} />
      <Button
        tone={suggested ? "main" : "plain"}
        disabled={change.isPending}
        onClick={() => change.mutate(!picture.surge)}
      >
        {picture.surge ? "Turn off surge mode" : "Turn on surge mode"}
      </Button>
    </section>
  );
}

type AlertsProps = { alerts: LiveAlert[]; at: string; onOpen: (incident: number) => void };

function Alerts({ alerts, at, onOpen }: AlertsProps) {
  const acknowledge = useMutation({
    mutationFn: (id: number) => api.post(`/alerts/${id}/acknowledge`),
  });
  if (alerts.length === 0) return null;
  return (
    <section
      aria-label="Alerts"
      className="grid gap-3 rounded-lg border-2 border-critical bg-white p-4"
    >
      <h2 className="text-lg font-semibold">Needs attention ({alerts.length})</h2>
      <ul className="grid gap-2">
        {alerts.map((alert) => (
          <li key={alert.id} className="flex flex-wrap items-center gap-3">
            <span role="alert">
              <strong>#{alert.incident_id}</strong> {ALERT[alert.kind]}
            </span>
            <span className="text-sm text-quiet">for {clock(alert.created_at, at)}</span>
            <Button className="ml-auto" onClick={() => onOpen(alert.incident_id)}>
              Open
            </Button>
            {alert.acknowledged_at ? (
              <span className="text-quiet">Being handled</span>
            ) : (
              <Button disabled={acknowledge.isPending} onClick={() => acknowledge.mutate(alert.id)}>
                I am on it
              </Button>
            )}
          </li>
        ))}
      </ul>
      <Problem error={acknowledge.error} />
    </section>
  );
}

type ItemProps = { incident: LiveIncident; at: string; selected: boolean; onSelect: () => void };

function QueueItem({ incident, at, selected, onSelect }: ItemProps) {
  const waiting = ["requested", "offered"].includes(incident.status);
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onSelect}
      className={`grid w-full gap-1 rounded-lg border-2 p-3 text-left ${selected ? "border-action" : "border-line"}`}
    >
      <span className="flex items-center gap-2 font-semibold">
        <Severity level={incident.severity} /> #{incident.id} {KIND[incident.kind]}
      </span>
      <span className="text-sm text-quiet">
        {STATUS[incident.status]}
        {waiting && `, ${clock(incident.waiting_since, at)}`}
        {incident.eta_seconds !== null && `, ${minutes(incident.eta_seconds)}`}
      </span>
      {incident.maybe_duplicate_of !== null && (
        <span className="text-sm font-semibold text-warning">
          Maybe the same as #{incident.maybe_duplicate_of}
        </span>
      )}
    </button>
  );
}

type DetailsProps = { incident: LiveIncident; onOpen: (incident: number) => void };

function Details({ incident, onOpen }: DetailsProps) {
  const raisedBy = RAISED_BY[incident.severity_source];
  const decisions = useDecisions(incident.id, `${incident.status}-${incident.unit_id}`);
  const note = useMutation({
    mutationFn: () => api.get<{ note: string | null }>(`/incidents/${incident.id}/note`),
  });
  return (
    <Card title={`#${incident.id} ${KIND[incident.kind]}`}>
      <p className="flex items-center gap-2">
        <Severity level={incident.severity} /> {STATUS[incident.status]}
      </p>
      {raisedBy && (
        <p className="text-sm text-quiet">
          {raisedBy}
          {incident.severity_sign && `: ${SIGN[incident.severity_sign]}`}.
        </p>
      )}
      {incident.maybe_duplicate_of !== null && (
        <MaybeDuplicate
          id={incident.id}
          other={incident.maybe_duplicate_of}
          canClose={["requested", "offered", "accepted"].includes(incident.status)}
          onOpen={onOpen}
        />
      )}
      {incident.diverted && incident.unit_id === null && (
        <p className="font-semibold text-warning">
          Its unit was called back for a P1. It keeps its bed and its place in the queue.
        </p>
      )}
      {incident.patient_aboard && (
        <p className="font-semibold text-warning">
          The patient is in a stopped ambulance. The replacement collects them there.
        </p>
      )}
      <dl className="grid grid-cols-2 gap-3">
        <div>
          <dt className="text-sm text-quiet">Unit</dt>
          <dd>{incident.unit ?? "None yet"}</dd>
        </div>
        <div>
          <dt className="text-sm text-quiet">Arrives in</dt>
          <dd>{incident.eta_seconds === null ? "Not driving" : minutes(incident.eta_seconds)}</dd>
        </div>
        <div className="col-span-2">
          <dt className="text-sm text-quiet">Hospital</dt>
          <dd>{incident.hospital ? `${incident.hospital}, bed held` : "No free bed yet"}</dd>
        </div>
      </dl>
      {note.data ? (
        <p className="rounded-lg border border-line p-3">{note.data.note ?? "No medical note."}</p>
      ) : (
        <Button onClick={() => note.mutate()}>Read medical note</Button>
      )}
      <Actions incident={incident} />
      <Problem error={note.error ?? decisions.error} />
      <History sent={incident.created_at} decisions={decisions.data} />
    </Card>
  );
}

type DuplicateProps = {
  id: number;
  other: number;
  canClose: boolean;
  onOpen: (incident: number) => void;
};

function MaybeDuplicate({ id, other, canClose, onOpen }: DuplicateProps) {
  const answer = useMutation({
    mutationFn: (same: boolean) =>
      same
        ? api.post(`/incidents/${id}/duplicate`, { of: other })
        : api.post(`/incidents/${id}/not-duplicate`),
    onSuccess: (_, same) => same && onOpen(other),
  });
  return (
    <section
      aria-label="Possible duplicate"
      className="grid gap-2 rounded-lg border border-warning p-3"
    >
      <p>
        <strong>Is this the same patient as #{other}?</strong> The reports are close together in
        place, time and words. If you are not sure, keep both.
      </p>
      <Button onClick={() => onOpen(other)}>Look at #{other}</Button>
      <Button disabled={answer.isPending} onClick={() => answer.mutate(false)}>
        No, different patients
      </Button>
      {canClose && (
        <Button disabled={answer.isPending} onClick={() => answer.mutate(true)}>
          Yes, close #{id}
        </Button>
      )}
      <Problem error={answer.error} />
    </section>
  );
}

function useDecisions(incident: number, version: string) {
  return useQuery({
    queryKey: ["decisions", incident, version],
    queryFn: () => api.get<Decision[]>(`/incidents/${incident}/decisions`),
    placeholderData: (previous) => previous,
  });
}

function Actions({ incident }: { incident: LiveIncident }) {
  const queryClient = useQueryClient();
  const [doing, setDoing] = useState<"reassign" | "severity" | "cancel" | null>(null);
  const [level, setLevel] = useState("");
  const [reason, setReason] = useState("");
  const act = useMutation({
    mutationFn: () =>
      doing === "reassign"
        ? api.post(`/incidents/${incident.id}/reassign`, { reason })
        : doing === "severity"
          ? api.put(`/incidents/${incident.id}/severity`, { severity: Number(level), reason })
          : api.post(`/incidents/${incident.id}/cancel`),
    onSuccess: () => {
      setDoing(null);
      setReason("");
      queryClient.invalidateQueries();
    },
  });
  const canCancel = incident.status !== "to_hospital";
  if (doing === null) {
    return (
      <div className="grid gap-2">
        {incident.unit_id !== null && (
          <Button tone="main" onClick={() => setDoing("reassign")}>
            Replace this unit
          </Button>
        )}
        <Button onClick={() => setDoing("severity")}>Change severity</Button>
        {canCancel && <Button onClick={() => setDoing("cancel")}>Cancel incident</Button>}
      </div>
    );
  }
  return (
    <form
      className="grid gap-3 rounded-lg border border-line p-3"
      onSubmit={(event) => {
        event.preventDefault();
        act.mutate();
      }}
    >
      {doing === "reassign" ? (
        <Field
          label={`Why replace ${incident.unit}?`}
          required
          minLength={3}
          maxLength={200}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
      ) : doing === "severity" ? (
        <>
          <Select
            label="New severity"
            value={level}
            onChange={setLevel}
            options={{ 1: "P1, life in danger", 2: "P2, serious", 3: "P3, can wait", 4: "P4" }}
          />
          <Field
            label="Why?"
            required
            minLength={3}
            maxLength={200}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </>
      ) : (
        <p>Cancel #{incident.id}? No ambulance will go.</p>
      )}
      <Problem error={act.error} />
      <div className="grid grid-cols-2 gap-2">
        <Button type="submit" tone="danger" disabled={act.isPending}>
          {doing === "reassign" ? "Replace" : doing === "severity" ? "Change" : "Yes, cancel"}
        </Button>
        <Button
          onClick={() => {
            act.reset();
            setDoing(null);
          }}
        >
          Go back
        </Button>
      </div>
    </form>
  );
}

function History({ sent, decisions }: { sent: string; decisions: Decision[] | undefined }) {
  return (
    <div className="grid gap-3">
      <h3 className="font-semibold">What happened</h3>
      {decisions?.map((decision) => (
        <div key={decision.created_at} className="rounded-lg border border-line p-3">
          <p>
            <strong>{decision.unit}</strong>
            {decision.outcome && `: ${OUTCOME[decision.outcome]}`}
          </p>
          <p className="text-sm text-quiet">{time(decision.created_at)}</p>
          <ul className="list-disc pl-5">
            {decision.reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
          <details className="mt-2">
            <summary className="cursor-pointer">
              Units compared ({decision.considered.length})
            </summary>
            <ul className="mt-1 grid gap-1 text-sm">
              {decision.considered.map((unit) => (
                <li key={unit.unit}>
                  {unit.unit}, {unit.equipment}, {minutes(unit.travel_seconds)}: {unit.note}
                </li>
              ))}
            </ul>
          </details>
        </div>
      ))}
      <p className="text-sm text-quiet">SOS saved {time(sent)}</p>
    </div>
  );
}

function Finished() {
  const recent = useQuery({
    queryKey: ["incidents"],
    queryFn: () => api.get<{ items: Incident[] }>("/incidents?limit=50"),
    refetchInterval: 10_000,
  });
  const over = (recent.data?.items ?? []).filter((one) =>
    ["completed", "cancelled"].includes(one.status),
  );
  if (over.length === 0) return null;
  return (
    <Card title="Recently finished">
      <ul>
        {over.slice(0, 10).map((incident) => (
          <FinishedItem key={incident.id} incident={incident} />
        ))}
      </ul>
    </Card>
  );
}

function FinishedItem({ incident }: { incident: Incident }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="grid gap-2 border-t border-line py-3">
      <p className="flex flex-wrap items-center gap-2">
        <Severity level={incident.severity} />
        <strong>
          #{incident.id} {KIND[incident.kind]}
        </strong>
        <span>{STATUS[incident.status]}</span>
        <span className="text-sm text-quiet">
          {incident.unit ? `Unit ${incident.unit}. ` : ""}
          {incident.hospital ?? ""}
        </span>
        <Button className="ml-auto" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Hide" : "What happened"}
        </Button>
      </p>
      {open && <FinishedHistory incident={incident} />}
    </li>
  );
}

function FinishedHistory({ incident }: { incident: Incident }) {
  const decisions = useDecisions(incident.id, incident.status);
  if (decisions.error) return <Problem error={decisions.error} />;
  return <History sent={incident.created_at} decisions={decisions.data} />;
}

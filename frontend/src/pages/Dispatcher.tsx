import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type Decision, type Incident } from "../api";
import { Button, Card, Problem, Severity, Stale } from "../ui";
import { KIND, STATUS, time } from "../words";

const isOver = (incident: Incident) => ["completed", "cancelled"].includes(incident.status);

export function Dispatcher() {
  const incidents = useQuery({
    queryKey: ["incidents"],
    queryFn: () => api.get<{ items: Incident[] }>("/incidents?limit=100"),
    refetchInterval: 2000,
  });
  const all = incidents.data?.items ?? [];
  const open = all
    .filter((incident) => !isOver(incident))
    .sort((a, b) => a.severity - b.severity || a.id - b.id);
  const finished = all.filter(isOver).slice(0, 20);

  return (
    <>
      <Stale failed={incidents.isError} />
      <Card title={`Open incidents (${open.length})`}>
        {incidents.isPending && <p role="status">Loading…</p>}
        {incidents.data && open.length === 0 && <p className="text-quiet">Nothing is open.</p>}
        <ul>
          {open.map((incident) => (
            <Row key={incident.id} incident={incident} />
          ))}
        </ul>
      </Card>
      {finished.length > 0 && (
        <Card title="Recently finished">
          <ul>
            {finished.map((incident) => (
              <Row key={incident.id} incident={incident} />
            ))}
          </ul>
        </Card>
      )}
    </>
  );
}

function Row({ incident }: { incident: Incident }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [sure, setSure] = useState(false);
  const decisions = useQuery({
    queryKey: ["decisions", incident.id, incident.unit],
    queryFn: () => api.get<Decision[]>(`/incidents/${incident.id}/decisions`),
    enabled: open,
  });
  const cancel = useMutation({
    mutationFn: () => api.post(`/incidents/${incident.id}/cancel`),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["incidents"] }),
  });
  const canCancel = !isOver(incident) && incident.status !== "to_hospital";

  return (
    <li className="grid gap-2 border-t border-line py-3">
      <p className="flex flex-wrap items-center gap-2">
        <Severity level={incident.severity} />
        <strong>
          #{incident.id} {KIND[incident.kind]}
        </strong>
        <span>{STATUS[incident.status]}</span>
      </p>
      <p className="text-sm text-quiet">
        {time(incident.created_at)}. {incident.unit ? `Unit ${incident.unit}` : "No unit"}.{" "}
        {incident.hospital ?? "No bed held"}.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Hide reasons" : "Why this unit?"}
        </Button>
        {canCancel && !sure && <Button onClick={() => setSure(true)}>Cancel</Button>}
        {canCancel && sure && (
          <>
            <Button tone="danger" disabled={cancel.isPending} onClick={() => cancel.mutate()}>
              Yes, cancel #{incident.id}
            </Button>
            <Button onClick={() => setSure(false)}>Keep it</Button>
          </>
        )}
      </div>
      <Problem error={cancel.error ?? decisions.error} />
      {open && decisions.data?.length === 0 && <p>No unit has been chosen yet.</p>}
      {open &&
        decisions.data?.map((decision) => (
          <div key={decision.created_at} className="rounded-lg border border-line p-3">
            <strong>{decision.unit}</strong>
            <ul className="list-disc pl-5">
              {decision.reasons.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </ul>
          </div>
        ))}
    </li>
  );
}

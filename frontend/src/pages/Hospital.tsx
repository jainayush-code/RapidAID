import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type BedType, type IncomingPatient } from "../api";
import { Updates } from "../Updates";
import { Button, Card, Field, Problem, Severity, Stale } from "../ui";
import { BED, KIND, STATUS } from "../words";

export function Hospital({ id }: { id: number }) {
  const incoming = useQuery({
    queryKey: ["incoming"],
    queryFn: () => api.get<IncomingPatient[]>(`/hospitals/${id}/incoming`),
    refetchInterval: 3000,
  });
  const beds = useQuery({
    queryKey: ["beds"],
    queryFn: () => api.get<Partial<Record<BedType, number>>>(`/hospitals/${id}/beds`),
    refetchInterval: 3000,
  });

  return (
    <>
      <Stale failed={incoming.isError || beds.isError} />
      <Card title="Patients on the way">
        {incoming.isPending && <p role="status">Loading…</p>}
        {incoming.data?.length === 0 && <p className="text-quiet">No one is on the way.</p>}
        <ul>
          {incoming.data?.map((patient) => (
            <Patient key={patient.incident_id} patient={patient} />
          ))}
        </ul>
      </Card>
      <Updates />
      <Card title="Free beds">
        <p className="text-quiet">Beds already held for a patient are not counted here.</p>
        <ul className="grid gap-4">
          {beds.data &&
            (Object.keys(BED) as BedType[]).map((type) => (
              <BedCount key={type} hospital={id} type={type} free={beds.data[type] ?? 0} />
            ))}
        </ul>
      </Card>
    </>
  );
}

function Patient({ patient }: { patient: IncomingPatient }) {
  const note = useMutation({
    mutationFn: () => api.get<{ note: string | null }>(`/incidents/${patient.incident_id}/note`),
  });
  return (
    <li className="grid gap-2 border-t border-line py-3">
      <p className="flex flex-wrap items-center gap-2">
        <Severity level={patient.severity} />
        <strong>{KIND[patient.kind]}</strong>
        <span>
          {BED[patient.bed_type]} bed held. {STATUS[patient.status]}.
        </span>
      </p>
      {note.data ? (
        <p className="rounded-lg border border-line p-3">{note.data.note ?? "No medical note."}</p>
      ) : (
        <Button className="justify-self-start" onClick={() => note.mutate()}>
          Read medical note
        </Button>
      )}
      <Problem error={note.error} />
    </li>
  );
}

function BedCount({ hospital, type, free }: { hospital: number; type: BedType; free: number }) {
  const queryClient = useQueryClient();
  // Empty until someone types, so live updates keep showing the real number.
  const [typed, setTyped] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (available: number) =>
      api.put(`/hospitals/${hospital}/beds/${type}`, { available }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["beds"] });
      setTyped(null);
    },
  });
  return (
    <li>
      <form
        className="grid grid-cols-[1fr_auto] items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate(Number(typed));
        }}
      >
        <Field
          label={BED[type]}
          type="number"
          min={0}
          max={10000}
          step={1}
          required
          value={typed ?? free}
          onChange={(event) => setTyped(event.target.value)}
        />
        <Button type="submit" disabled={typed === null || save.isPending}>
          Save
        </Button>
      </form>
      <Problem error={save.error} />
    </li>
  );
}

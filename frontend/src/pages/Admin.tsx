import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { type AuditEntry, api, type Hospital, type Unit, type User } from "../api";
import { ResponseReport } from "../ResponseReport";
import { SystemStatus } from "../SystemStatus";
import { Button, Card, Field, Problem, Select } from "../ui";
import { time } from "../words";
import { Comparison } from "./Comparison";

const TABS = {
  users: "Users",
  hospitals: "Hospitals",
  ambulances: "Ambulances",
  "audit-log": "Audit log",
} as const;
type ListName = keyof typeof TABS;
const REPORTS = { "response-times": "Response times", strategies: "Strategies" } as const;
type Tab = ListName | keyof typeof REPORTS;

export function Admin() {
  const [tab, setTab] = useState<Tab>("users");
  return (
    <>
      <nav className="flex flex-wrap gap-2" aria-label="Admin sections">
        {(Object.entries({ ...TABS, ...REPORTS }) as [Tab, string][]).map(([name, label]) => (
          <Button
            key={name}
            tone={tab === name ? "main" : "plain"}
            aria-current={tab === name ? "page" : undefined}
            onClick={() => setTab(name)}
          >
            {label}
          </Button>
        ))}
      </nav>
      {tab === "users" && <Users />}
      {tab === "hospitals" && <Hospitals />}
      {tab === "ambulances" && <Ambulances />}
      {tab === "audit-log" && <AuditLog />}
      {tab === "response-times" && <ResponseReport />}
      {tab === "strategies" && <Comparison />}
      <Card title="System status">
        <SystemStatus />
      </Card>
    </>
  );
}

function useList<T>(name: ListName) {
  return useQuery({ queryKey: ["admin", name], queryFn: () => api.get<T[]>(`/admin/${name}`) });
}

type ListProps = { columns: string[]; rows: ReactNode[][] | undefined; error: Error | null };

function List({ columns, rows, error }: ListProps) {
  if (error) return <Problem error={error} />;
  if (!rows) return <p role="status">Loading…</p>;
  if (rows.length === 0) return <p className="text-quiet">Nothing here yet.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left">
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column} className="py-2 pr-4 text-sm font-normal text-quiet">
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={String(row[0])} className="border-t border-line">
              {row.map((cell, index) => (
                <td key={columns[index]} className="py-2 pr-4">
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

type FormProps = { name: ListName; title: string; body: () => unknown; children: ReactNode };

function AddForm({ name, title, body, children }: FormProps) {
  const queryClient = useQueryClient();
  const add = useMutation({
    mutationFn: () => api.post(`/admin/${name}`, body()),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["admin"] }),
  });
  return (
    <Card title={title}>
      <form
        className="grid gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          add.mutate();
        }}
      >
        {children}
        <Problem error={add.error} />
        {add.isSuccess && (
          <p role="status" className="text-good">
            Added.
          </p>
        )}
        <Button type="submit" tone="main" disabled={add.isPending}>
          Add
        </Button>
      </form>
    </Card>
  );
}

const ROLES = {
  caller: "Caller",
  driver: "Driver",
  hospital: "Hospital staff",
  dispatcher: "Dispatcher",
  admin: "Admin",
};

function Users() {
  const users = useList<User>("users");
  const hospitals = useList<Hospital>("hospitals");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState("");
  const [hospital, setHospital] = useState("");
  const names = Object.fromEntries((hospitals.data ?? []).map((h) => [h.id, h.name]));
  return (
    <>
      <Card title="Users">
        <List
          columns={["ID", "Email", "Role", "Hospital"]}
          rows={users.data?.map((u) => [
            u.id,
            u.email,
            ROLES[u.role],
            u.hospital_id ? names[u.hospital_id] : "",
          ])}
          error={users.error}
        />
      </Card>
      <AddForm
        name="users"
        title="Add a user"
        body={() => ({
          email,
          password,
          role,
          hospital_id: role === "hospital" ? Number(hospital) : null,
        })}
      >
        <Field
          label="Email"
          type="email"
          required
          autoComplete="off"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
        <Field
          label="Password"
          type="password"
          required
          minLength={12}
          hint="At least 12 characters"
          autoComplete="new-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
        />
        <Select label="Role" value={role} onChange={setRole} options={ROLES} />
        {role === "hospital" && (
          <Select label="Hospital" value={hospital} onChange={setHospital} options={names} />
        )}
      </AddForm>
    </>
  );
}

function Hospitals() {
  const hospitals = useList<Hospital>("hospitals");
  const [name, setName] = useState("");
  const [latitude, setLatitude] = useState("");
  const [longitude, setLongitude] = useState("");
  const [specialties, setSpecialties] = useState("");
  return (
    <>
      <Card title="Hospitals">
        <List
          columns={["ID", "Name", "Specialties"]}
          rows={hospitals.data?.map((h) => [h.id, h.name, h.specialties?.join(", ") || "None"])}
          error={hospitals.error}
        />
      </Card>
      <AddForm
        name="hospitals"
        title="Add a hospital"
        body={() => ({
          name,
          latitude: Number(latitude),
          longitude: Number(longitude),
          specialties: specialties
            .split(",")
            .map((word) => word.trim().toLowerCase())
            .filter(Boolean),
        })}
      >
        <Field label="Name" required value={name} onChange={(e) => setName(e.target.value)} />
        <Field
          label="Latitude"
          type="number"
          step="any"
          min={-90}
          max={90}
          required
          value={latitude}
          onChange={(event) => setLatitude(event.target.value)}
        />
        <Field
          label="Longitude"
          type="number"
          step="any"
          min={-180}
          max={180}
          required
          value={longitude}
          onChange={(event) => setLongitude(event.target.value)}
        />
        <Field
          label="Specialties"
          hint="Separated by commas. Dispatch uses: cardiac, trauma"
          value={specialties}
          onChange={(event) => setSpecialties(event.target.value)}
        />
      </AddForm>
    </>
  );
}

const EQUIPMENT = { basic: "Basic", advanced: "Advanced" };

function Ambulances() {
  const units = useList<Unit>("ambulances");
  const users = useList<User>("users");
  const [registration, setRegistration] = useState("");
  const [equipment, setEquipment] = useState("");
  const [driver, setDriver] = useState("");
  const drivers = (users.data ?? []).filter((user) => user.role === "driver");
  const emails = Object.fromEntries(drivers.map((user) => [user.id, user.email]));
  const taken = new Set(units.data?.map((unit) => unit.driver_id));
  const free = drivers.filter((user) => !taken.has(user.id));
  return (
    <>
      <Card title="Ambulances">
        <List
          columns={["Unit", "Equipment", "Status", "Driver"]}
          rows={units.data?.map((unit) => [
            unit.registration,
            EQUIPMENT[unit.equipment],
            unit.status,
            unit.driver_id ? emails[unit.driver_id] : "None",
          ])}
          error={units.error}
        />
      </Card>
      <AddForm
        name="ambulances"
        title="Add an ambulance"
        body={() => ({ registration, equipment, driver_id: Number(driver) })}
      >
        <Field
          label="Registration"
          required
          maxLength={20}
          value={registration}
          onChange={(event) => setRegistration(event.target.value)}
        />
        <Select label="Equipment" value={equipment} onChange={setEquipment} options={EQUIPMENT} />
        <Select
          label="Driver (only drivers without a unit are listed)"
          value={driver}
          onChange={setDriver}
          options={Object.fromEntries(free.map((user) => [user.id, user.email]))}
        />
      </AddForm>
    </>
  );
}

function AuditLog() {
  const entries = useList<AuditEntry>("audit-log");
  return (
    <Card title="Audit log">
      <p className="text-quiet">The latest 50 entries. They cannot be edited or deleted.</p>
      <List
        columns={["ID", "Time", "By user", "Action", "Target"]}
        rows={entries.data?.map((entry) => [
          entry.id,
          time(entry.at),
          entry.actor_id,
          entry.action,
          entry.target,
        ])}
        error={entries.error}
      />
    </Card>
  );
}

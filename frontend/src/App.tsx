import { useQuery } from "@tanstack/react-query";
import { fetchReadiness, type Readiness } from "./status";

const HEADLINE: Record<Readiness["status"], string> = {
  ready: "All systems running",
  degraded: "Running, but live positions are unavailable",
  unavailable: "New requests cannot be saved",
};

const TONE: Record<Readiness["status"], string> = {
  ready: "text-good",
  degraded: "text-warning",
  unavailable: "text-critical",
};

function Part({ name, up }: { name: string; up: boolean }) {
  return (
    <li className="flex justify-between border-t border-line py-3">
      <span>{name}</span>
      <span className={up ? "text-good" : "font-semibold text-critical"}>
        {up ? "Running" : "Down"}
      </span>
    </li>
  );
}

function SystemStatus() {
  const { data, isPending, isError } = useQuery({
    queryKey: ["readiness"],
    queryFn: fetchReadiness,
    refetchInterval: 5000,
    retry: false,
  });

  if (isPending) return <p role="status">Checking the system…</p>;
  if (isError) {
    return (
      <p role="alert" className="font-semibold text-critical">
        Cannot reach the API. Trying again every 5 seconds.
      </p>
    );
  }
  return (
    <>
      <p role="status" className={`mb-4 text-lg font-semibold ${TONE[data.status]}`}>
        {HEADLINE[data.status]}
      </p>
      <ul>
        <Part name="API" up />
        <Part name="Database" up={data.database === "up"} />
        <Part name="Live data (Redis)" up={data.redis === "up"} />
      </ul>
    </>
  );
}

export function App() {
  return (
    <>
      <p className="bg-ink px-4 py-2 text-center text-sm text-white">
        Simulation only. In a real emergency, phone your local emergency number.
      </p>
      <main className="mx-auto max-w-xl px-4 py-12">
        <h1 className="text-3xl font-bold">RapidAid</h1>
        <p className="mt-2 text-quiet">
          The right ambulance, to the right patient, to the right hospital.
        </p>
        <section
          aria-labelledby="status-title"
          className="mt-8 rounded-lg border border-line bg-white p-6"
        >
          <h2 id="status-title" className="mb-3 text-sm text-quiet">
            System status
          </h2>
          <SystemStatus />
        </section>
      </main>
    </>
  );
}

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

export function SystemStatus() {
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

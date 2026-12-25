export type Readiness = {
  status: "ready" | "degraded" | "unavailable";
  database: "up" | "down";
  redis: "up" | "down";
};

export async function fetchReadiness(): Promise<Readiness> {
  const response = await fetch("/health/ready");
  // 503 is a real answer from the API: it says which part is down.
  if (!response.ok && response.status !== 503) {
    throw new Error(`The API answered ${response.status}`);
  }
  return response.json();
}

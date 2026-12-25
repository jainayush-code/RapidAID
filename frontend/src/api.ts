import type { components } from "./schema";

type Schemas = components["schemas"];
export type User = Schemas["UserOut"];
export type Role = User["role"];
export type Incident = Schemas["IncidentOut"];
export type Sos = Schemas["Sos"];
export type Trip = Schemas["Trip"];
export type Step = Schemas["Step"];
export type Unit = Schemas["UnitOut"];
export type Decision = Schemas["DecisionOut"];
export type IncomingPatient = Schemas["IncomingPatient"];
export type Hospital = Schemas["HospitalOut"];
export type AuditEntry = Schemas["AuditOut"];
export type BedType = Schemas["BedType"];
export type Place = Schemas["Position"];
export type Inbox = Schemas["Inbox"];
export type ResponseTimes = Schemas["ResponseTimes"];
export type SimulatedDay = Schemas["SimulatedDay"];
export type Strategy = Schemas["StrategyName"];
export type PublishedResults = Schemas["Published"];
export type LivePicture = Schemas["LivePicture"];
export type LiveIncident = Schemas["LiveIncident"];
export type LiveUnit = Schemas["LiveUnit"];
export type LiveAlert = Schemas["LiveAlert"];

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

// Kept in memory only, so a script injected into the page cannot find it in storage.
let accessToken: string | null = null;
let onSignedOut = () => {};
let refreshing: Promise<boolean> | null = null;

export function whenSignedOut(callback: () => void) {
  onSignedOut = callback;
}

/** For live connections, which send the token themselves. Null means: sign in again. */
export async function tokenForSocket(renew: boolean): Promise<string | null> {
  if ((renew || !accessToken) && !(await refresh())) onSignedOut();
  return accessToken;
}

function randomHex(bytes: number) {
  const values = crypto.getRandomValues(new Uint8Array(bytes));
  return Array.from(values, (value) => value.toString(16).padStart(2, "0")).join("");
}

async function send(method: string, path: string, body?: unknown, headers?: HeadersInit) {
  const all = new Headers(headers);
  // The trace starts here, at the click, and follows the request through every program.
  all.set("traceparent", `00-${randomHex(16)}-${randomHex(8)}-01`);
  if (accessToken) all.set("Authorization", `Bearer ${accessToken}`);
  if (body !== undefined) all.set("Content-Type", "application/json");
  return fetch(`/api/v1${path}`, {
    method,
    headers: all,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

async function read<T>(response: Response): Promise<T> {
  if (response.ok) return response.status === 204 ? (undefined as T) : response.json();
  const reply = await response.json().catch(() => null);
  throw new ApiError(response.status, reply?.error?.message ?? "Something went wrong. Try again.");
}

/** Swap the refresh cookie for a new access token. False means: sign in again. */
export function refresh(): Promise<boolean> {
  async function swap() {
    const response = await send("POST", "/auth/refresh");
    if (response.status === 401) {
      accessToken = null;
      return false;
    }
    accessToken = (await read<Schemas["AccessToken"]>(response)).access_token;
    return true;
  }
  // Each token works once. The lock stops two tabs from using the same one together,
  // which the server would treat as a stolen session.
  refreshing ??= navigator.locks.request("rapidaid-refresh", swap).finally(() => {
    refreshing = null;
  });
  return refreshing;
}

async function request<T>(method: string, path: string, body?: unknown, headers?: HeadersInit) {
  let response = await send(method, path, body, headers);
  if (response.status === 401) {
    if (await refresh()) response = await send(method, path, body, headers);
    if (response.status === 401) onSignedOut();
  }
  return read<T>(response);
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: unknown, headers?: HeadersInit) =>
    request<T>("POST", path, body, headers),
  put: <T>(path: string, body: unknown) => request<T>("PUT", path, body),
  patch: <T>(path: string, body: unknown) => request<T>("PATCH", path, body),
};

export async function signIn(email: string, password: string) {
  accessToken = null;
  const response = await send("POST", "/auth/login", { email, password });
  accessToken = (await read<Schemas["AccessToken"]>(response)).access_token;
}

/** A public demo tells visitors the password its accounts share. */
export const demoPassword = async () => (await api.get<Schemas["Demo"]>("/auth/demo")).password;

export async function signUp(email: string, password: string) {
  await read(await send("POST", "/auth/register", { email, password }));
}

export async function signOut() {
  await send("POST", "/auth/logout");
  accessToken = null;
}

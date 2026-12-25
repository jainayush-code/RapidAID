import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { api, refresh, signOut, type User, whenSignedOut } from "./api";
import { Admin } from "./pages/Admin";
import { Caller } from "./pages/Caller";
import { ControlRoom } from "./pages/ControlRoom";
import { Driver } from "./pages/Driver";
import { Hospital } from "./pages/Hospital";
import { SignIn } from "./pages/SignIn";
import { Button, Problem } from "./ui";

type Session = "loading" | "signed out" | User;

function Home({ user }: { user: User }) {
  switch (user.role) {
    case "caller":
      return <Caller />;
    case "driver":
      return <Driver />;
    case "hospital":
      return user.hospital_id === null ? null : <Hospital id={user.hospital_id} />;
    case "dispatcher":
      return <ControlRoom />;
    case "admin":
      return <Admin />;
  }
}

export function App() {
  const queryClient = useQueryClient();
  const [session, setSession] = useState<Session>("loading");
  const [error, setError] = useState<Error | null>(null);

  const load = useCallback(async () => setSession(await api.get<User>("/auth/me")), []);
  const leave = useCallback(() => {
    // The next person on this computer must not see this person's data.
    queryClient.clear();
    setSession("signed out");
  }, [queryClient]);
  const start = useCallback(async () => {
    setError(null);
    try {
      if (await refresh()) await load();
      else setSession("signed out");
    } catch (problem) {
      setError(problem as Error);
    }
  }, [load]);

  useEffect(() => {
    whenSignedOut(leave);
    start();
  }, [leave, start]);

  const user = typeof session === "object" ? session : null;
  const width =
    user?.role === "dispatcher" ? "max-w-7xl" : user?.role === "admin" ? "max-w-4xl" : "max-w-lg";
  return (
    <>
      <p className="bg-ink px-4 py-2 text-center text-sm text-white">
        Simulation only. In a real emergency, phone your local emergency number.
      </p>
      <main className={`mx-auto grid gap-5 px-4 py-8 ${width}`}>
        <header className="flex items-center justify-between gap-4">
          <h1 className="text-2xl font-bold">RapidAid</h1>
          {user && (
            <div className="flex min-w-0 items-center gap-3">
              <span className="truncate text-sm text-quiet">{user.email}</span>
              <Button className="shrink-0" onClick={() => signOut().then(leave, setError)}>
                Sign out
              </Button>
            </div>
          )}
        </header>
        <Problem error={error} />
        {error && session === "loading" && <Button onClick={start}>Try again</Button>}
        {session === "loading" && !error && <p role="status">Loading…</p>}
        {session === "signed out" && <SignIn onDone={load} />}
        {user && <Home user={user} />}
      </main>
    </>
  );
}

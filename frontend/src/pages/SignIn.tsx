import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { demoPassword, signIn, signUp } from "../api";
import { Button, Card, Field, Problem } from "../ui";

const VISITORS = {
  dispatcher: "See the control room",
  caller: "Ask for an ambulance",
  driver20: "Drive an ambulance",
  hospital: "Receive patients",
};

function TryIt({ onDone }: { onDone: () => Promise<void> }) {
  const demo = useQuery({ queryKey: ["demo"], queryFn: demoPassword, retry: false });
  const password = demo.data;
  const enter = useMutation({
    mutationFn: async (name: string) => {
      await signIn(`${name}@example.com`, password ?? "");
      await onDone();
    },
  });
  if (!password) return null;
  return (
    <Card title="Try the demo">
      <p>
        An invented city with moving ambulances. Other visitors use the same accounts, so please do
        not type anything private.
      </p>
      <div className="grid gap-2 sm:grid-cols-2">
        {Object.entries(VISITORS).map(([name, label]) => (
          <Button key={name} disabled={enter.isPending} onClick={() => enter.mutate(name)}>
            {label}
          </Button>
        ))}
      </div>
      <Problem error={enter.error} />
    </Card>
  );
}

export function SignIn({ onDone }: { onDone: () => Promise<void> }) {
  const [creating, setCreating] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const enter = useMutation({
    mutationFn: async () => {
      if (creating) await signUp(email, password);
      await signIn(email, password);
      await onDone();
    },
  });

  return (
    <>
      <TryIt onDone={onDone} />
      <Card title={creating ? "Create an account" : "Sign in"}>
        <form
          className="grid gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            enter.mutate();
          }}
        >
          <Field
            label="Email"
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
          <Field
            label="Password"
            type="password"
            autoComplete={creating ? "new-password" : "current-password"}
            required
            minLength={creating ? 12 : undefined}
            hint={creating ? "At least 12 characters" : undefined}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          <Problem error={enter.error} />
          <Button type="submit" tone="main" disabled={enter.isPending}>
            {creating ? "Create account" : "Sign in"}
          </Button>
        </form>
        <Button
          onClick={() => {
            enter.reset();
            setCreating(!creating);
          }}
        >
          {creating ? "I already have an account" : "Create a caller account"}
        </Button>
      </Card>
    </>
  );
}

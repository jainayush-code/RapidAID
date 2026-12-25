import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { signIn, signUp } from "../api";
import { Button, Card, Field, Problem } from "../ui";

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
  );
}

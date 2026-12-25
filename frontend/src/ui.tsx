import { type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, useId } from "react";

const TONES = {
  main: "bg-action text-white",
  danger: "bg-critical text-white",
  plain: "border border-line bg-white text-ink",
};

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { tone?: keyof typeof TONES };

export function Button({ tone = "plain", className = "", ...rest }: ButtonProps) {
  return (
    <button
      type="button"
      className={`min-h-12 rounded-lg px-4 py-2 font-semibold disabled:opacity-60 ${TONES[tone]} ${className}`}
      {...rest}
    />
  );
}

type FieldProps = InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: string };

export function Field({ label, hint, ...rest }: FieldProps) {
  const id = useId();
  return (
    <div className="grid gap-1">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        aria-describedby={hint ? `${id}-hint` : undefined}
        className="min-h-12 w-full rounded-lg border border-line bg-white px-3"
        {...rest}
      />
      {hint && (
        <p id={`${id}-hint`} className="text-sm text-quiet">
          {hint}
        </p>
      )}
    </div>
  );
}

type SelectProps = {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: Record<string, string>;
};

export function Select({ label, value, onChange, options }: SelectProps) {
  const id = useId();
  return (
    <div className="grid gap-1">
      <label htmlFor={id}>{label}</label>
      <select
        id={id}
        required
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="min-h-12 w-full rounded-lg border border-line bg-white px-3"
      >
        <option value="" disabled>
          Choose one
        </option>
        {Object.entries(options).map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </select>
    </div>
  );
}

export function Card({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <section className="grid content-start gap-4 rounded-lg border border-line bg-white p-5">
      {title && <h2 className="text-lg font-semibold">{title}</h2>}
      {children}
    </section>
  );
}

export function Problem({ error }: { error: Error | null }) {
  if (!error) return null;
  // Fetch throws a TypeError when the network is down; its own text means little to people.
  const text =
    error instanceof TypeError ? "No connection. Check it and try again." : error.message;
  return (
    <p role="alert" className="font-semibold text-critical">
      {text}
    </p>
  );
}

/** Shown above old data when updates stop, so nobody mistakes it for live. */
export function Stale({ failed }: { failed: boolean }) {
  if (!failed) return null;
  return (
    <p role="status" className="rounded-lg border border-warning px-3 py-2 text-warning">
      Connection lost. This may be out of date. Reconnecting…
    </p>
  );
}

export function Severity({ level }: { level: number }) {
  const tone = level === 1 ? "bg-critical text-white" : "border border-line";
  return <span className={`rounded px-2 py-0.5 text-sm font-bold ${tone}`}>P{level}</span>;
}

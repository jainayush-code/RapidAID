import { type PointerEvent, useState } from "react";
import type { SimulatedDay } from "./api";
import { STRATEGY, STRATEGY_COLOUR } from "./words";

const WIDTH = 640;
const HEIGHT = 260;
const LEFT = 44;
const RIGHT = 12;
const TOP = 12;
const BOTTOM = 40;

type Props = { minutes: number[]; results: SimulatedDay["results"] };

/** How many patients had been reached after each number of minutes. Higher is better. */
export function ReachCurve({ minutes, results }: Props) {
  const [at, setAt] = useState<number | null>(null);
  const last = minutes.at(-1) ?? 60;
  const x = (minute: number) => LEFT + (minute / last) * (WIDTH - LEFT - RIGHT);
  const y = (percent: number) => TOP + (1 - percent / 100) * (HEIGHT - TOP - BOTTOM);
  const chosen = at === null ? undefined : minutes[at];

  function follow(event: PointerEvent<SVGSVGElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    const place = ((event.clientX - box.left) / box.width) * WIDTH;
    const step = ((place - LEFT) / (WIDTH - LEFT - RIGHT)) * (minutes.length - 1);
    setAt(Math.max(0, Math.min(minutes.length - 1, Math.round(step))));
  }

  return (
    <figure className="grid content-start gap-2">
      <figcaption className="text-sm text-quiet">
        Percent of patients reached within this many minutes. Higher is better.
      </figcaption>
      <ul className="flex flex-wrap gap-x-5 gap-y-1">
        {results.map((result) => (
          <li key={result.strategy} className="flex items-center gap-2">
            <span
              aria-hidden="true"
              className="h-1 w-6 rounded"
              style={{ background: STRATEGY_COLOUR[result.strategy] }}
            />
            {STRATEGY[result.strategy]}
            {at !== null && <strong>{result.reached[at]?.toFixed(0)}%</strong>}
          </li>
        ))}
        <li className="w-full text-sm text-quiet">
          {chosen === undefined ? "Point at the chart for exact values" : `Within ${chosen} min`}
        </li>
      </ul>
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        role="img"
        aria-label="Patients reached over time. The same figures are in the table below."
        className="w-full touch-pan-y"
        onPointerMove={follow}
        onPointerLeave={() => setAt(null)}
      >
        {[0, 25, 50, 75, 100].map((percent) => (
          <g key={percent}>
            <line
              x1={LEFT}
              x2={WIDTH - RIGHT}
              y1={y(percent)}
              y2={y(percent)}
              className="stroke-line"
            />
            <text x={LEFT - 6} y={y(percent) + 4} textAnchor="end" className="fill-quiet text-xs">
              {percent}%
            </text>
          </g>
        ))}
        {minutes
          .filter((minute) => minute % 10 === 0)
          .map((minute) => (
            <text
              key={minute}
              x={x(minute)}
              y={HEIGHT - BOTTOM + 18}
              textAnchor="middle"
              className="fill-quiet text-xs"
            >
              {minute}
            </text>
          ))}
        <text
          x={(LEFT + WIDTH - RIGHT) / 2}
          y={HEIGHT - 4}
          textAnchor="middle"
          className="fill-quiet text-xs"
        >
          Minutes since the SOS
        </text>
        {chosen !== undefined && (
          <line
            x1={x(chosen)}
            x2={x(chosen)}
            y1={TOP}
            y2={HEIGHT - BOTTOM}
            className="stroke-quiet"
          />
        )}
        {results.map((result) => (
          <polyline
            key={result.strategy}
            points={result.reached.map((p, i) => `${x(minutes[i] ?? 0)},${y(p)}`).join(" ")}
            fill="none"
            stroke={STRATEGY_COLOUR[result.strategy]}
            strokeWidth={2}
            strokeLinejoin="round"
          />
        ))}
        {chosen !== undefined &&
          results.map((result) => (
            <circle
              key={result.strategy}
              cx={x(chosen)}
              cy={y(result.reached[at ?? 0] ?? 0)}
              r={4}
              fill={STRATEGY_COLOUR[result.strategy]}
              className="stroke-white"
              strokeWidth={2}
            />
          ))}
      </svg>
    </figure>
  );
}

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, type PublishedResults, type SimulatedDay, type Strategy } from "../api";
import { ReachCurve } from "../ReachCurve";
import { Button, Card, Problem, Select } from "../ui";
import { SCENARIO, STRATEGY } from "../words";

type Measure = keyof SimulatedDay["results"][number]["summary"];
const MEASURES: Record<Measure, string> = {
  average: "Average",
  p90: "90% reached within",
  longest: "Longest wait",
  p1_average: "P1 average",
  p1_p90: "90% of P1 reached within",
  minor_average: "P3 and P4 average",
  p1_advanced_in_time: "P1 reached by an advanced unit within 15 minutes",
};
const LAST_DAY = 9999;

function show(measure: Measure, value: number) {
  return measure === "p1_advanced_in_time" ? `${value.toFixed(0)}%` : `${value.toFixed(1)} min`;
}

export function Comparison() {
  const [scenario, setScenario] = useState<SimulatedDay["scenario"]>("major_accident");
  const [seed, setSeed] = useState(1);
  const [left, setLeft] = useState<Strategy>("nearest_first");
  const [right, setRight] = useState<Strategy>("batch_optimal");
  const day = useQuery({
    queryKey: ["simulated-day", scenario, seed],
    queryFn: () => api.get<SimulatedDay>(`/simulations/day?scenario=${scenario}&seed=${seed}`),
    placeholderData: (previous) => previous,
    staleTime: Number.POSITIVE_INFINITY, // a seed always gives the same day
  });
  const pair = [...new Set([left, right])].flatMap(
    (name) => day.data?.results.find((result) => result.strategy === name) ?? [],
  );
  return (
    <>
      <Card title="Compare dispatch strategies">
        <p>
          An invented city with 20 units is played from midnight to midnight, once per strategy.
          Patients, roads and drivers are the same each time, so only the choice of unit differs.
          Nothing here touches the live city.
        </p>
        <div className="grid items-end gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Select
            label="Kind of day"
            value={scenario}
            onChange={(value) => setScenario(value as typeof scenario)}
            options={SCENARIO}
          />
          <Select
            label="First strategy"
            value={left}
            onChange={(value) => setLeft(value as Strategy)}
            options={STRATEGY}
          />
          <Select
            label="Second strategy"
            value={right}
            onChange={(value) => setRight(value as Strategy)}
            options={STRATEGY}
          />
          <Button
            tone="main"
            disabled={day.isFetching}
            onClick={() => setSeed((seed % LAST_DAY) + 1)}
          >
            Play another day
          </Button>
        </div>
        <Problem error={day.error} />
        {!day.data && !day.error && <p role="status">Playing the day…</p>}
        {day.data && (
          <div className={`grid gap-6 lg:grid-cols-2 ${day.isPlaceholderData ? "opacity-50" : ""}`}>
            <ReachCurve minutes={day.data.minutes} results={pair} />
            <DayTable day={day.data} pair={pair} />
          </div>
        )}
      </Card>
      <Published />
    </>
  );
}

function DayTable({ day, pair }: { day: SimulatedDay; pair: SimulatedDay["results"] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left">
        <caption className="pb-2 text-left text-sm text-quiet">
          Day {day.seed}: {day.incidents} patients. Time from the SOS until a unit arrives.
        </caption>
        <thead>
          <tr className="text-sm text-quiet">
            <th className="py-2 pr-4 font-normal">Measure</th>
            {pair.map((result) => (
              <th key={result.strategy} className="py-2 pr-4 font-normal">
                {STRATEGY[result.strategy]}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {(Object.keys(MEASURES) as Measure[]).map((measure) => (
            <tr key={measure} className="border-t border-line">
              <td className="py-2 pr-4">{MEASURES[measure]}</td>
              {pair.map((result) => (
                <td key={result.strategy} className="py-2 pr-4">
                  {show(measure, result.summary[measure])}
                </td>
              ))}
            </tr>
          ))}
          {[10, 20, 30].map((minute) => (
            <tr key={minute} className="border-t border-line">
              <td className="py-2 pr-4">Reached within {minute} minutes</td>
              {pair.map((result) => (
                <td key={result.strategy} className="py-2 pr-4">
                  {result.reached[day.minutes.indexOf(minute)]?.toFixed(0)}%
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Published() {
  const published = useQuery({
    queryKey: ["published-results"],
    queryFn: () => api.get<PublishedResults>("/simulations/published"),
    staleTime: Number.POSITIVE_INFINITY,
  });
  if (published.error) return <Problem error={published.error} />;
  if (!published.data) return null;
  return (
    <Card title={`Results over ${published.data.days} days`}>
      <p>
        One day can be luck. These are averages, with the 95% range of the difference from nearest
        first. A range that crosses zero means no clear difference.
      </p>
      {published.data.scenarios.map((result) => (
        <div key={result.scenario} className="overflow-x-auto">
          <table className="w-full text-left">
            <caption className="pb-2 text-left font-semibold">
              {SCENARIO[result.scenario]}, {result.incidents.toLocaleString()} patients
            </caption>
            <thead>
              <tr className="text-sm text-quiet">
                <th className="py-2 pr-4 font-normal">Measure</th>
                {result.strategies.map(({ strategy }) => (
                  <th key={strategy} className="py-2 pr-4 font-normal">
                    {STRATEGY[strategy]}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {(Object.keys(MEASURES) as Measure[]).map((measure) => (
                <tr key={measure} className="border-t border-line align-top">
                  <td className="py-2 pr-4">{MEASURES[measure]}</td>
                  {result.strategies.map(({ strategy, summary, change }) => (
                    <td key={strategy} className="py-2 pr-4">
                      {show(measure, summary[measure])}
                      {strategy !== "nearest_first" && change[measure] && (
                        <span className="block text-sm text-quiet">
                          {signed(change[measure].low)} to {signed(change[measure].high)}
                        </span>
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </Card>
  );
}

function signed(value: number) {
  return `${value > 0 ? "+" : ""}${value.toFixed(1)}`;
}

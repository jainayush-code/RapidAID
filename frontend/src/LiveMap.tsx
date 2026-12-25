import { lazy, Suspense } from "react";
import type { LivePicture } from "./api";

// Loaded only by people who see a map: it is larger than the rest of the app together.
const CityMap = lazy(() => import("./CityMap"));

type Props = {
  picture: LivePicture | null;
  selected?: number | null;
  onSelect?: (incident: number) => void;
};

export function LiveMap({ picture, ...rest }: Props) {
  const loading = <p className="p-4 text-quiet">Loading the map…</p>;
  if (!picture) return loading;
  return (
    <Suspense fallback={loading}>
      <CityMap picture={picture} {...rest} />
    </Suspense>
  );
}

import {
  type GeoJSONSource,
  LngLatBounds,
  Map as MapLibre,
  Marker,
  NavigationControl,
  Popup,
  setWorkerUrl,
} from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import { useEffect, useRef, useState } from "react";
import type { LivePicture, LiveUnit, Place } from "./api";

setWorkerUrl(workerUrl);

const QUIET_SECONDS = 30;
const INK = "#16202e";
const ACTION = "#1d5fbf";
const GOOD = "#1c7048";
const QUIET = "#526070";
const CRITICAL = "#c02626";

type Props = {
  picture: LivePicture;
  selected?: number | null;
  onSelect?: (incident: number) => void;
};

const at = (place: Place): [number, number] => [place.longitude, place.latitude];
const lost = (unit: LiveUnit) => unit.seen_seconds_ago > QUIET_SECONDS;

function label(text: string, colour: string, onClick?: () => void) {
  const element = document.createElement(onClick ? "button" : "div");
  element.textContent = text;
  element.style.cssText = `background:${colour};color:#fff;font:600 12px system-ui;padding:3px 7px;border-radius:6px;border:2px solid #fff;white-space:nowrap`;
  if (onClick) {
    element.style.cursor = "pointer";
    element.addEventListener("click", onClick);
  }
  return element;
}

/** The line from a unit to where it is going next. */
function heading(picture: LivePicture, incidentId: number | null | undefined) {
  const incident = picture.incidents.find((one) => one.id === incidentId);
  const unit = picture.units.find((one) => one.id === incident?.unit_id);
  if (!incident || !unit) return null;
  const hospital = picture.hospitals.find((one) => one.id === incident.hospital_id);
  const goal = incident.status === "to_hospital" ? hospital : incident;
  return goal ? [at(unit), at(goal)] : null;
}

export default function CityMap({ picture, selected, onSelect }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<MapLibre | null>(null);
  const markers = useRef(new Map<string, Marker>());
  const select = useRef(onSelect);
  const fitted = useRef("");
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    select.current = onSelect;
  });

  useEffect(() => {
    if (!box.current) return;
    let created: MapLibre;
    try {
      created = new MapLibre({
        container: box.current,
        center: [75.79, 26.91],
        zoom: 11.5,
        maxZoom: 18,
        style: {
          version: 8,
          sources: {
            streets: {
              type: "raster",
              tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
              tileSize: 256,
              maxzoom: 19,
              attribution: "© OpenStreetMap contributors",
            },
          },
          layers: [
            { id: "land", type: "background", paint: { "background-color": "#e8ecf1" } },
            { id: "streets", type: "raster", source: "streets", paint: { "raster-opacity": 0.6 } },
          ],
        },
      });
    } catch {
      setFailed(true); // no WebGL on this computer
      return;
    }
    created.addControl(new NavigationControl({ showCompass: false }));
    created.on("style.load", () => {
      const empty = { type: "FeatureCollection" as const, features: [] };
      created.addSource("heading", { type: "geojson", data: empty });
      created.addLayer({
        id: "heading",
        type: "line",
        source: "heading",
        paint: { "line-color": ACTION, "line-width": 3, "line-dasharray": [2, 1.5] },
      });
      // Free units are drawn as shapes, not page elements, so thousands stay smooth.
      created.addSource("free", { type: "geojson", data: empty });
      created.addLayer({
        id: "free",
        type: "circle",
        source: "free",
        paint: {
          "circle-radius": 7,
          "circle-color": ["case", ["get", "lost"], QUIET, GOOD],
          "circle-stroke-color": "#fff",
          "circle-stroke-width": 2,
        },
      });
      created.on("click", "free", (event) => {
        const unit = event.features?.[0]?.properties;
        if (!unit) return;
        new Popup()
          .setLngLat(event.lngLat)
          .setText(`${unit.name}: ${unit.lost ? "no signal" : "free"}`)
          .addTo(created);
      });
      setReady(true);
    });
    map.current = created;
    const drawn = markers.current;
    return () => {
      drawn.clear();
      map.current = null;
      setReady(false);
      created.remove();
    };
  }, []);

  useEffect(() => {
    const current = map.current;
    if (!current || !ready) return;
    const wanted = new Map<string, { place: Place; text: string; colour: string; id?: number }>();
    for (const hospital of picture.hospitals) {
      wanted.set(`h${hospital.id}`, { place: hospital, text: `H ${hospital.name}`, colour: INK });
    }
    for (const incident of picture.incidents) {
      const text = `P${incident.severity} #${incident.id}`;
      const colour = incident.severity === 1 ? CRITICAL : QUIET;
      wanted.set(`i${incident.id}`, { place: incident, text, colour, id: incident.id });
    }
    const free: LiveUnit[] = [];
    for (const unit of picture.units) {
      if (unit.incident_id === null) free.push(unit);
      else {
        const text = lost(unit) ? `${unit.registration}, no signal` : unit.registration;
        wanted.set(`u${unit.id}`, { place: unit, text, colour: lost(unit) ? QUIET : ACTION });
      }
    }

    for (const [key, marker] of markers.current) {
      if (wanted.has(key)) continue;
      marker.remove();
      markers.current.delete(key);
    }
    for (const [key, { place, text, colour, id }] of wanted) {
      const existing = markers.current.get(key);
      if (existing && existing.getElement().textContent === text) {
        existing.setLngLat(at(place));
        continue;
      }
      existing?.remove();
      const click = id !== undefined && select.current ? () => select.current?.(id) : undefined;
      const marker = new Marker({ element: label(text, colour, click) });
      markers.current.set(key, marker.setLngLat(at(place)).addTo(current));
    }

    current.getSource<GeoJSONSource>("free")?.setData({
      type: "FeatureCollection",
      features: free.map((unit) => ({
        type: "Feature",
        geometry: { type: "Point", coordinates: at(unit) },
        properties: { name: unit.registration, lost: lost(unit) },
      })),
    });
    const line = heading(picture, selected);
    current.getSource<GeoJSONSource>("heading")?.setData({
      type: "FeatureCollection",
      features: line
        ? [{ type: "Feature", geometry: { type: "LineString", coordinates: line }, properties: {} }]
        : [],
    });

    // Move the view only when the subject changes, never while someone is looking around.
    const chosen = picture.incidents.find((one) => one.id === selected);
    const subject = `${selected}-${chosen?.unit_id}-${chosen?.status === "to_hospital"}`;
    const points = line ?? (chosen ? [at(chosen)] : []);
    if (subject !== fitted.current && points.length > 0) {
      fitted.current = subject;
      const bounds = new LngLatBounds();
      for (const point of points) bounds.extend(point);
      current.fitBounds(bounds, { padding: 70, maxZoom: 14, duration: 500 });
    }
  }, [picture, ready, selected]);

  if (failed) {
    return (
      <p className="p-4 text-quiet">
        This device cannot draw the map. The lists on this page have the same information.
      </p>
    );
  }
  return <div ref={box} className="h-full w-full rounded-lg" />;
}

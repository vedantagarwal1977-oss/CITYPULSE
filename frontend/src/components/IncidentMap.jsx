import L from "leaflet";
import { MapContainer, Marker, Popup, TileLayer, Tooltip, useMap } from "react-leaflet";
import MarkerClusterGroup from "react-leaflet-cluster";
import { useEffect } from "react";
import { Link } from "react-router-dom";
import "leaflet/dist/leaflet.css";
import "react-leaflet-cluster/dist/assets/MarkerCluster.css";
import "react-leaflet-cluster/dist/assets/MarkerCluster.Default.css";
import { SLA_LABEL, categoryColor, formatNumber, formatRelativeTime, placeholderFor } from "../lib/format";
import { Badge, cx } from "./ui";

const DELHI_CENTER = [28.6139, 77.209];
const DELHI_BOUNDS = [
  [28.4041, 76.8389],
  [28.8830, 77.3482],
];
const markerRefs = new Map();

function FitBounds({ points, follow }) {
  const map = useMap();
  useEffect(() => {
    if (!follow) return;
    if (!points.length) {
      map.fitBounds(DELHI_BOUNDS, { padding: [24, 24], maxZoom: 11 });
      return;
    }
    if (points.length === 1) {
      map.setView([points[0].latitude, points[0].longitude], 13);
      return;
    }
    const bounds = points.map((point) => [point.latitude, point.longitude]);
    map.fitBounds(bounds, { padding: [36, 36], maxZoom: 12 });
  }, [map, points, follow]);
  return null;
}

function FocusIncident({ selectedId, points }) {
  const map = useMap();
  useEffect(() => {
    if (!selectedId) return;
    const point = points.find((incident) => String(incident.id) === String(selectedId));
    if (!point) return;
    map.setView([point.latitude, point.longitude], 14, { animate: true });
    const marker = markerRefs.get(String(selectedId));
    if (marker) {
      window.setTimeout(() => marker.openPopup(), 180);
    }
  }, [map, selectedId, points]);
  return null;
}

function incidentIcon(incident) {
  const breached = incident.sla?.state === "breached";
  const color = breached ? "#BE4848" : categoryColor(incident.category);
  return L.divIcon({
    className: "citypulse-marker",
    html: `<span style="display:block;width:18px;height:18px;border-radius:50%;border:3px solid ${breached ? "#7F1D1D" : "#FFFFFF"};background:${color};box-shadow:0 2px 8px rgba(16,42,67,.28)"></span>`,
    iconSize: [18, 18],
    iconAnchor: [9, 9],
    popupAnchor: [0, -10],
  });
}

function clusterIcon(cluster) {
  const count = cluster.getChildCount();
  const size = count >= 100 ? 44 : count >= 10 ? 38 : 32;
  return L.divIcon({
    html: `<div style="display:flex;width:${size}px;height:${size}px;align-items:center;justify-content:center;border-radius:50%;border:3px solid #FFFFFF;background:#147D7A;color:#FFFFFF;font:700 12px/1 Inter,system-ui,sans-serif;box-shadow:0 3px 12px rgba(16,42,67,.28)">${count}</div>`,
    className: "citypulse-cluster",
    iconSize: [size, size],
  });
}

export default function IncidentMap({
  incidents = [],
  height = 420,
  zoom = 11,
  center,
  follow = true,
  className = "",
  selectedId = null,
  onMarkerClick,
  id,
}) {
  const points = incidents.filter((incident) => incident.latitude && incident.longitude);
  const mapCenter = center || (points.length === 1 ? [points[0].latitude, points[0].longitude] : DELHI_CENTER);

  return (
    <div id={id} className={cx("overflow-hidden rounded-2xl border border-[var(--color-border)] bg-slate-100", className)} style={{ height }}>
      <MapContainer center={mapCenter} zoom={zoom} style={{ height: "100%", width: "100%" }} scrollWheelZoom>
        <TileLayer
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        />
        <FitBounds points={points} follow={follow} />
        <FocusIncident selectedId={selectedId} points={points} />
        <MarkerClusterGroup
          chunkedLoading
          maxClusterRadius={48}
          disableClusteringAtZoom={15}
          spiderfyOnMaxZoom
          showCoverageOnHover={false}
          iconCreateFunction={clusterIcon}
        >
          {points.map((incident) => {
            const breached = incident.sla?.state === "breached";
            return (
              <Marker
                key={incident.id}
                position={[incident.latitude, incident.longitude]}
                icon={incidentIcon(incident)}
                ref={(marker) => {
                  if (marker) markerRefs.set(String(incident.id), marker);
                  else markerRefs.delete(String(incident.id));
                }}
                eventHandlers={{
                  click: () => onMarkerClick?.(incident.id),
                }}
              >
                <Tooltip direction="top" offset={[0, -8]} opacity={0.95}>
                  <span className="text-[11px] font-semibold">{incident.title?.slice(0, 60)}</span>
                </Tooltip>
                <Popup>
                  <div className="min-w-[220px] space-y-2">
                    <img
                      src={incident.primary_image_url ? incident.primary_image_url : placeholderFor(incident.category)}
                      alt=""
                      className="h-24 w-full rounded-lg object-cover"
                    />
                    <div className="flex flex-wrap gap-1">
                      <Badge tone="info">{incident.category}</Badge>
                      <Badge tone={breached ? "critical" : incident.severity >= 65 ? "high" : "low"}>
                        {SLA_LABEL(incident.sla?.state)}
                      </Badge>
                    </div>
                    <p className="text-xs font-bold text-slate-900">{incident.title}</p>
                    <p className="text-[11px] text-slate-600">
                      {incident.affected_area} · severity {formatNumber(incident.severity)} · {incident.report_count} report(s)
                    </p>
                    <p className="text-[11px] text-slate-500">
                      {formatRelativeTime(incident.first_report_at)} · {incident.department}
                    </p>
                    <Link to={`/incidents/${incident.id}`} className="text-xs font-bold text-[var(--color-cobalt)]">
                      Open incident →
                    </Link>
                  </div>
                </Popup>
              </Marker>
            );
          })}
        </MarkerClusterGroup>
      </MapContainer>
    </div>
  );
}

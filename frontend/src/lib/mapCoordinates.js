function coordinate(value, min, max) {
  if (
    (typeof value !== "number" && typeof value !== "string") ||
    (typeof value === "string" && !value.trim())
  ) {
    return null;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed >= min && parsed <= max ? parsed : null;
}

export function getMapCoordinates(incident) {
  const latitude = coordinate(incident?.latitude, -90, 90);
  const longitude = coordinate(incident?.longitude, -180, 180);
  return latitude === null || longitude === null ? null : { latitude, longitude };
}

export function hasValidCoordinates(incident) {
  return getMapCoordinates(incident) !== null;
}

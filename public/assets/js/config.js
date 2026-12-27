// Public frontend configuration only — never place secrets here.
export const CONFIG = {
  API_BASE_URL: window.location.origin,
  DEFAULT_CENTER: [12.9716, 77.5946],
  OSM_TILE_URL: "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
  OSM_ATTRIBUTION: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  RIDER_PING_INTERVAL_MS: 5000,
  REQUEST_TIMEOUT_MS: 15000,
};

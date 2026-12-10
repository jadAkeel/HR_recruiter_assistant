import { normalizeApiBaseUrl, resolveWebSocketApiBase } from '../api/urls';

export const WS_API_BASE = resolveWebSocketApiBase(
  normalizeApiBaseUrl(import.meta.env.VITE_API_BASE_URL),
  window.location.origin,
  import.meta.env.VITE_WS_BASE_URL,
);

export function buildApiWebSocketUrl(path: string): string {
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  return `${WS_API_BASE}${normalizedPath}`;
}

export function buildAuthenticatedWebSocketUrl(path: string): string {
  const token = localStorage.getItem('access_token');
  const url = new URL(buildApiWebSocketUrl(path));
  if (token) {
    url.searchParams.set('token', token);
  }
  return url.toString();
}

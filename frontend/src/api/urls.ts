/** Normalize both API origins and URLs that already include the API prefix. */
export function normalizeApiBaseUrl(value = '/api/v1'): string {
  const url = value.trim().replace(/\/+$/, '') || '/api/v1';
  if (/^https?:\/\//.test(url) && !url.endsWith('/api/v1')) {
    return `${url}/api/v1`;
  }
  return url;
}

/** WebSockets can use a direct backend URL when HTTP uses a frontend proxy. */
export function resolveWebSocketApiBase(apiBase: string, origin: string, override?: string): string {
  const url = new URL(normalizeApiBaseUrl(override || apiBase), origin);
  url.protocol = url.protocol === 'https:' || url.protocol === 'wss:' ? 'wss:' : 'ws:';
  return url.toString().replace(/\/$/, '');
}

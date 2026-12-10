import assert from 'node:assert/strict';
import { test } from 'node:test';
import { normalizeApiBaseUrl, resolveWebSocketApiBase } from '../src/api/urls.ts';

test('absolute API prefixes and trailing slashes are normalized without duplication', () => {
  assert.equal(normalizeApiBaseUrl('https://api.example.com/api/v1/'), 'https://api.example.com/api/v1');
  assert.equal(normalizeApiBaseUrl(' https://api.example.com/ '), 'https://api.example.com/api/v1');
  assert.equal(normalizeApiBaseUrl('https://api.example.com/backend'), 'https://api.example.com/backend/api/v1');
});

test('relative API paths keep the same-origin proxy', () => {
  assert.equal(normalizeApiBaseUrl(), '/api/v1');
  assert.equal(normalizeApiBaseUrl('  '), '/api/v1');
  assert.equal(normalizeApiBaseUrl('/api/v1/'), '/api/v1');
});

test('WebSockets resolve local development and HTTPS deployment URLs', () => {
  assert.equal(resolveWebSocketApiBase('/api/v1', 'http://127.0.0.1:5187'), 'ws://127.0.0.1:5187/api/v1');
  assert.equal(resolveWebSocketApiBase('/api/v1', 'https://app.example.com'), 'wss://app.example.com/api/v1');
});

test('WebSockets can bypass the HTTP proxy with a direct backend override', () => {
  assert.equal(resolveWebSocketApiBase('/api/v1', 'https://app.example.com', 'https://api.example.com/api/v1/'), 'wss://api.example.com/api/v1');
});

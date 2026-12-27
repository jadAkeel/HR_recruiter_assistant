import axios from 'axios';
import type { InternalAxiosRequestConfig } from 'axios';
import { normalizeApiBaseUrl } from './urls';

type RetriableRequestConfig = InternalAxiosRequestConfig & { _retry?: boolean };

export const API_BASE_URL = normalizeApiBaseUrl(import.meta.env.VITE_API_BASE_URL);
let refreshPromise: Promise<string> | null = null;
let warmupPromise: Promise<void> | null = null;
let lastWarmupAt = 0;

const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 60_000,
});

export function warmApi(): Promise<void> {
  if (Date.now() - lastWarmupAt < 60_000) {
    return Promise.resolve();
  }
  if (warmupPromise) return warmupPromise;

  warmupPromise = (async () => {
    // A sleeping free server has been seen to need more than 90 seconds.
    const deadline = Date.now() + 180_000;

    while (Date.now() < deadline) {
      try {
        const { data } = await axios.get(`${API_BASE_URL}/health`, { timeout: 15_000 });
        if (data?.status === 'ok') {
          lastWarmupAt = Date.now();
          return;
        }
      } catch {
        // Still starting; try again until the deadline.
      }
      await new Promise((resolve) => setTimeout(resolve, 2_000));
    }

    throw new Error('The server is still starting. Please try again in a minute.');
  })().finally(() => {
    warmupPromise = null;
  });

  return warmupPromise;
}

api.interceptors.request.use((config) => {
  const token = localStorage.getItem('access_token');
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

api.interceptors.response.use(
  (res) => res,
  async (error) => {
    const originalRequest = error.config as RetriableRequestConfig | undefined;
    if (error.response?.status === 401 && originalRequest && originalRequest.url !== '/auth/login' && !originalRequest._retry) {
      originalRequest._retry = true;
      const refreshToken = localStorage.getItem('refresh_token');
      if (refreshToken) {
        try {
          if (!refreshPromise) {
            refreshPromise = axios
              .post(`${API_BASE_URL}/auth/refresh`, { refresh_token: refreshToken }, { timeout: 15_000 })
              .then(({ data }) => {
                localStorage.setItem('access_token', data.access_token);
                localStorage.setItem('refresh_token', data.refresh_token);
                return data.access_token as string;
              })
              .finally(() => {
                refreshPromise = null;
              });
          }
          const accessToken = await refreshPromise;
          originalRequest.headers.Authorization = `Bearer ${accessToken}`;
          return api(originalRequest);
        } catch (refreshError) {
          const refreshStatus = axios.isAxiosError(refreshError) ? refreshError.response?.status : undefined;
          if (refreshStatus === 400 || refreshStatus === 401 || refreshStatus === 403) {
            localStorage.removeItem('access_token');
            localStorage.removeItem('refresh_token');
            window.location.href = '/login';
          }
          return Promise.reject(refreshError);
        }
      } else {
        localStorage.removeItem('access_token');
        localStorage.removeItem('refresh_token');
        window.location.href = '/login';
      }
    }
    return Promise.reject(error);
  }
);

export async function voiceStart(sessionId: string): Promise<{ session_id: string; status: string }> {
  const { data } = await api.post(`/voice/start/${sessionId}`);
  return data;
}

export async function voiceProcess(params: {
  audio: string;
  session_id?: string;
  question_id?: string;
  question_text?: string;
  skill?: string;
  difficulty?: string;
}): Promise<{
  transcript: string;
  score: number;
  feedback: string;
  strengths: string[];
  weaknesses: string[];
  language_detected: string;
  audio?: string;
}> {
  const { data } = await api.post('/voice/process', params);
  return data;
}

export async function voiceProcessUpload(
  file: Blob,
  formFields: Record<string, string> = {},
): Promise<{
  transcript: string;
  score: number;
  feedback: string;
  strengths: string[];
  weaknesses: string[];
  language_detected: string;
  audio?: string;
}> {
  const formData = new FormData();
  formData.append('file', file, 'recording.webm');
  Object.entries(formFields).forEach(([k, v]) => formData.append(k, v));
  const { data } = await api.post('/voice/process/upload', formData);
  return data;
}

export async function voiceStatus(sessionId: string): Promise<{
  session_id: string;
  status: string;
  answers_count: number;
  started_at: number | null;
}> {
  const { data } = await api.get(`/voice/status/${sessionId}`);
  return data;
}

export default api;

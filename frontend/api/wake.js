// Called by the Vercel cron jobs in vercel.json on working days. Render puts a free
// service to sleep after 15 idle minutes and needs about a minute to start it again,
// so this wakes it before anyone arrives. The backend then keeps itself awake until
// the end of the working day (KEEP_ALIVE_ENABLED).
const HEALTH_URL = 'https://ai-recuriter-yoy5.onrender.com/api/v1/health';

export const config = { maxDuration: 180 };

export default async function handler(_request, response) {
  const deadline = Date.now() + 150_000;
  while (Date.now() < deadline) {
    try {
      const health = await fetch(HEALTH_URL, { signal: AbortSignal.timeout(60_000) });
      if (health.ok) return response.status(200).json({ awake: true });
    } catch {
      // Still starting; try again until the deadline.
    }
    await new Promise((resolve) => setTimeout(resolve, 3_000));
  }
  return response.status(504).json({ awake: false });
}

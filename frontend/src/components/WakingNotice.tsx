import { useEffect, useState } from 'react';

/** Explains a slow first request: the free server sleeps when idle and takes a minute or two to start. */
export default function WakingNotice() {
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => setVisible(true), 4_000);
    return () => clearTimeout(timer);
  }, []);

  if (!visible) return null;
  return (
    <p role="status" className="text-center text-sm text-gray-600">
      The server is starting up. This can take up to two minutes; please keep this page open.
    </p>
  );
}

export const scoreColor = (score: number) => {
  if (score >= 0.7) return 'text-green-600';
  if (score >= 0.4) return 'text-yellow-600';
  return 'text-red-600';
};

export const scoreBg = (score: number) => {
  if (score >= 0.7) return 'bg-green-500';
  if (score >= 0.4) return 'bg-yellow-500';
  return 'bg-red-500';
};

export const scoreRing = (score: number) => {
  if (score >= 0.7) return 'stroke-green-500';
  if (score >= 0.4) return 'stroke-yellow-500';
  return 'stroke-red-500';
};

export const matchConfidence = (score: number) => {
  if (score >= 0.85) return { label: 'High', color: 'text-green-700 bg-green-50 border-green-200' };
  if (score >= 0.7) return { label: 'Good', color: 'text-green-600 bg-green-50 border-green-200' };
  if (score >= 0.5) return { label: 'Moderate', color: 'text-yellow-600 bg-yellow-50 border-yellow-200' };
  if (score >= 0.3) return { label: 'Low', color: 'text-orange-600 bg-orange-50 border-orange-200' };
  return { label: 'Weak', color: 'text-red-600 bg-red-50 border-red-200' };
};

export const pctValue = (value?: number | null) => Math.max(0, Math.min(100, (value ?? 0) * 100));
export const formatPct = (value?: number | null) => `${pctValue(value).toFixed(1)}%`;

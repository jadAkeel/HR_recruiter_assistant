import { useState, useEffect, useRef } from 'react';
import api from '../../api/client';
import { AlertTriangle, GitCompare, Loader2, Star, TrendingUp } from 'lucide-react';
import type { ApiParams, Candidate, Job, MatchResult, SkillCategory } from '../../types/api';
import { getApiErrorMessage } from '../../utils/errors';
import CandidatePreview from './matching/CandidatePreview';
import MatchCard from './matching/MatchCard';
import MatchingFilters from './matching/MatchingFilters';

const MATCHING_JOB_STORAGE_KEY = 'matching:selectedJobId';

export default function Matching() {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [candidates, setCandidates] = useState<Record<string, Candidate>>({});
  const [selectedJobId, setSelectedJobId] = useState(() => window.localStorage.getItem(MATCHING_JOB_STORAGE_KEY) || '');
  const [results, setResults] = useState<MatchResult[]>([]);
  const [loading, setLoading] = useState(false);
  const [savedLoading, setSavedLoading] = useState(Boolean(selectedJobId));
  const [resultSource, setResultSource] = useState<'none' | 'saved' | 'fresh'>('none');
  const [minScore, setMinScore] = useState(0);
  const [showOverqualified, setShowOverqualified] = useState(false);
  const [previewCandidate, setPreviewCandidate] = useState<(Candidate & { match?: MatchResult }) | null>(null);
  const [expandedAnalysis, setExpandedAnalysis] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const perPage = 5;

  const [skillCategories, setSkillCategories] = useState<SkillCategory>({});
  const [error, setError] = useState<string | null>(null);
  const savedLoadRequestRef = useRef(0);

  useEffect(() => {
    Promise.all([
      api.get<Job[]>('/jobs'),
      api.get<Candidate[]>('/candidates'),
      api.get<SkillCategory>('/skills/categories'),
    ]).then(([jobsRes, candRes, catRes]) => {
      setJobs(Array.isArray(jobsRes.data) ? jobsRes.data : []);
      const map: Record<string, Candidate> = {};
      (Array.isArray(candRes.data) ? candRes.data : []).forEach((c) => {
        map[c.candidate_id] = c;
      });
      setCandidates(map);
      setSkillCategories(catRes.data || {});
    }).catch((err: unknown) => {
      setError(getApiErrorMessage(err, 'Could not load matching data. Please try again.'));
    });
  }, []);

  useEffect(() => {
    if (!selectedJobId) return;

    const requestId = ++savedLoadRequestRef.current;

    api.get<{ results?: MatchResult[] }>(`/jobs/${selectedJobId}/matches`)
      .then(({ data }) => {
        if (savedLoadRequestRef.current !== requestId) return;
        const savedResults = (data.results || []).sort((a, b) => b.score - a.score);
        setResults(savedResults);
        setResultSource(savedResults.length > 0 ? 'saved' : 'none');
      })
      .catch(() => {
        if (savedLoadRequestRef.current !== requestId) return;
        setResults([]);
        setResultSource('none');
      })
      .finally(() => {
        if (savedLoadRequestRef.current === requestId) {
          setSavedLoading(false);
        }
      });
  }, [selectedJobId]);

  const handleJobChange = (jobId: string) => {
    if (jobId === selectedJobId) return;
    savedLoadRequestRef.current += 1;
    setSelectedJobId(jobId);
    setPreviewCandidate(null);
    setExpandedAnalysis(null);
    setPage(1);
    setError(null);
    setResults([]);
    setResultSource('none');
    setSavedLoading(Boolean(jobId));

    if (jobId) {
      window.localStorage.setItem(MATCHING_JOB_STORAGE_KEY, jobId);
    } else {
      window.localStorage.removeItem(MATCHING_JOB_STORAGE_KEY);
    }
  };

  const handleMatch = async (params: ApiParams) => {
    if (!selectedJobId) return;
    savedLoadRequestRef.current += 1;
    setSavedLoading(false);
    setLoading(true);
    setPage(1);
    setError(null);
    try {
      const { data } = await api.post<{ results?: MatchResult[] }>(`/jobs/${selectedJobId}/match`, null, { params });
      setResults((data.results || []).sort((a, b) => b.score - a.score));
      setResultSource('fresh');
    } catch (err: unknown) {
      setError(getApiErrorMessage(err, 'Matching request failed'));
      setResults([]);
      setResultSource('none');
    }
    setLoading(false);
  };

  const selectedJob = jobs.find((j) => j.job_id === selectedJobId);

  const filteredResults = results.filter((r) => {
    if (r.score < minScore) return false;
    if (!showOverqualified && r.reasoning?.overqualified) return false;
    return true;
  });

  const paginatedResults = filteredResults.slice(0, page * perPage);

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-bold text-gray-900">Candidate Matching</h1>
        {selectedJob && (
          <span className="text-sm text-gray-500">
            <TrendingUp className="w-4 h-4 inline mr-1" />
            {results.length} candidates ranked{resultSource === 'saved' ? ' from saved results' : ''}
          </span>
        )}
      </div>

      {/* ── Job Selection ── */}
      <MatchingFilters jobs={jobs} selectedJobId={selectedJobId} skillCategories={skillCategories}
        loading={loading} savedLoading={savedLoading} onJobChange={handleJobChange} onMatch={handleMatch} />

      {/* ── Post-match filters ── */}
      {results.length > 0 && (
        <div className="bg-white rounded-xl shadow-sm border p-4 mb-6">
          <div className="flex items-center gap-6 flex-wrap">
            <div className="flex items-center gap-2">
              <label className="text-sm text-gray-600">Min Score:</label>
              <input type="range" min={0} max={100} value={Math.round(minScore * 100)}
                onChange={(e) => setMinScore(Number(e.target.value) / 100)}
                className="w-24 accent-blue-600" />
              <span className="text-sm font-medium w-10">{Math.round(minScore * 100)}%</span>
            </div>
            <label className="flex items-center gap-2 text-sm text-gray-600 cursor-pointer">
              <input type="checkbox" checked={showOverqualified}
                onChange={(e) => setShowOverqualified(e.target.checked)}
                className="rounded accent-blue-600" />
              Include overqualified
            </label>
            <span className="text-sm text-gray-400 ml-auto">
              <Star className="w-3 h-3 inline mr-1" />
              {filteredResults.length} of {results.length} shown
            </span>
          </div>
        </div>
      )}

      {/* ── Results ── */}
      <div className="space-y-3">
        {loading && (
          <div className="text-center py-12 text-gray-400">
            <Loader2 className="w-8 h-8 mx-auto mb-3 animate-spin" />
            <p>Running semantic matching...</p>
          </div>
        )}

        {!loading && savedLoading && (
          <div className="text-center py-12 text-gray-400">
            <Loader2 className="w-8 h-8 mx-auto mb-3 animate-spin" />
            <p>Loading saved matches...</p>
          </div>
        )}

        {error && (
          <div role="alert" className="bg-red-50 border border-red-200 rounded-xl p-4 mb-4">
            <div className="flex items-start gap-3">
              <AlertTriangle className="w-5 h-5 text-red-500 mt-0.5 flex-shrink-0" />
              <div>
                <p className="text-sm font-medium text-red-800">Matching Error</p>
                <p className="text-sm text-red-600 mt-1">{error}</p>
                <p className="text-xs text-red-500 mt-2">
                  Please try again. If deep reranking is enabled, you can also retry without it.
                </p>
              </div>
            </div>
          </div>
        )}

        {paginatedResults.map((match, index) => (
          <MatchCard key={match.candidate_id} match={match} candidate={candidates[match.candidate_id]}
            position={index + 1} isExpanded={expandedAnalysis === match.candidate_id}
            onToggleAnalysis={() => setExpandedAnalysis(expandedAnalysis === match.candidate_id ? null : match.candidate_id)}
            onPreview={setPreviewCandidate} />
        ))}

        {!loading && filteredResults.length > perPage && paginatedResults.length < filteredResults.length && (
          <div className="text-center pt-2">
            <button onClick={() => setPage(p => p + 1)}
              className="px-4 py-2 text-sm text-blue-600 border border-blue-200 rounded-lg hover:bg-blue-50">
              Show more ({filteredResults.length - paginatedResults.length} remaining)
            </button>
          </div>
        )}

        {!loading && !savedLoading && !error && filteredResults.length === 0 && (
          <div className="text-center py-12 text-gray-400">
            <GitCompare className="w-12 h-12 mx-auto mb-3 opacity-50" />
            <p>{results.length > 0 ? 'No candidates match the current filters.' : selectedJobId ? 'No saved matches yet. Run matching for this job.' : 'Select a job and click Match.'}</p>
          </div>
        )}
      </div>

      {previewCandidate && <CandidatePreview candidate={previewCandidate} onClose={() => setPreviewCandidate(null)} />}
    </div>
  );
}

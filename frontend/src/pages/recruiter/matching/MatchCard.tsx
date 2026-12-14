import { AlertTriangle, BarChart3, Brain, CheckCircle2, ChevronDown, ChevronUp, TrendingUp, XCircle } from 'lucide-react';
import type { Candidate, MatchResult } from '../../../types/api';
import RankingBasis from './RankingBasis';
import { formatPct, matchConfidence, pctValue, scoreBg, scoreColor, scoreRing } from './presentation';

interface MatchCardProps {
  match: MatchResult;
  candidate?: Candidate;
  position: number;
  isExpanded: boolean;
  onToggleAnalysis: () => void;
  onPreview: (candidate: Candidate & { match?: MatchResult }) => void;
}

const rankBadge = (rank: number) => {
  const colors = ['bg-yellow-400 text-yellow-900', 'bg-gray-300 text-gray-700', 'bg-orange-300 text-orange-800'];
  const color = rank <= 3 ? colors[rank - 1] : 'bg-gray-100 text-gray-500';
  return (
    <span className={`inline-flex items-center justify-center w-7 h-7 rounded-full text-xs font-bold ${color}`}>
      {rank}
    </span>
  );
};

export default function MatchCard({ match, candidate, position, isExpanded, onToggleAnalysis, onPreview }: MatchCardProps) {
  const displayName = candidate?.full_name || match.candidate_name || `Candidate ${match.candidate_id.slice(0, 8)}`;
  const displayEmail = candidate?.email || match.candidate_email;
  const displaySkills = candidate?.skills?.length ? candidate.skills : (match.candidate_skills || []);
  const reasoning = match.reasoning ?? {};
  const matchedSkills = reasoning.matched_required ?? [];
  const missingSkills = reasoning.missing_required ?? [];
  const optionalSkills = reasoning.matched_optional ?? [];
  const isOverqualified = reasoning.overqualified;
  const rank = reasoning.rank || position;
  const pct = pctValue(match.score);
  const pctLabel = formatPct(match.score);
  const confidence = matchConfidence(match.score);

  return (
    <div
      className="bg-white rounded-xl shadow-sm border hover:shadow-md transition-all">
      <div
        className="p-4 cursor-pointer"
        onClick={() => onPreview({ ...(candidate || {
          candidate_id: match.candidate_id,
          full_name: match.candidate_name || null,
          email: match.candidate_email || null,
          phone: null,
          skills: match.candidate_skills || [],
          experience: [],
          education: [],
          projects: [],
          total_years_experience: match.candidate_total_years_experience ?? null,
          raw_text: '',
        }), match })}
      >
        <div className="flex items-center gap-4">
          {rankBadge(rank)}

          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-2">
              <span className="font-medium text-gray-900">
                {displayName}
              </span>
              <span className={`px-2 py-0.5 rounded-full text-xs border font-medium ${confidence.color}`}>
                {confidence.label}
              </span>
              {displayEmail && <span className="text-xs text-gray-400 hidden sm:inline">{displayEmail}</span>}
              {isOverqualified && (
                <span className="flex items-center gap-1 px-1.5 py-0.5 bg-orange-100 text-orange-700 rounded text-xs">
                  <AlertTriangle className="w-3 h-3" /> Overqualified
                </span>
              )}
            </div>

            <div className="flex gap-1 flex-wrap mt-1.5">
              {displaySkills.slice(0, 8).map((s: string) => {
                const isMatched = matchedSkills.includes(s);
                return (
                  <span key={s} className={`inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded text-xs ${
                    isMatched ? 'bg-green-100 text-green-700' : 'bg-gray-100 text-gray-500'
                  }`}>
                    {isMatched ? <CheckCircle2 className="w-2.5 h-2.5" /> : null}
                    {s}
                  </span>
                );
              })}
              {displaySkills.length > 8 && (
                <span className="text-xs text-gray-400">+{displaySkills.length - 8}</span>
              )}
            </div>

            {missingSkills.length > 0 && (
              <div className="flex items-center gap-1 mt-1">
                <XCircle className="w-3 h-3 text-red-400" />
                <span className="text-xs text-red-400">Missing: </span>
                {missingSkills.slice(0, 5).map((s: string) => (
                  <span key={s} className="px-1.5 py-0.5 bg-red-50 text-red-500 rounded text-xs">{s}</span>
                ))}
                {missingSkills.length > 5 && (
                  <span className="text-xs text-red-300">+{missingSkills.length - 5}</span>
                )}
              </div>
            )}
          </div>

          <div className="text-right flex flex-col items-end gap-1.5 flex-shrink-0">
            <div className="relative w-14 h-14">
              <svg className="w-14 h-14 -rotate-90" viewBox="0 0 36 36">
                <circle cx="18" cy="18" r="16" fill="none" stroke="#e5e7eb" strokeWidth="3" />
                <circle cx="18" cy="18" r="16" fill="none"
                  className={scoreRing(match.score)}
                  strokeWidth="3"
                  strokeDasharray={`${pct * 0.5027} 50.27`}
                  strokeLinecap="round" />
              </svg>
              <span className={`absolute inset-0 flex items-center justify-center text-sm font-bold ${scoreColor(match.score)}`}>
                {pctLabel}
              </span>
            </div>
            <div className="text-[10px] text-gray-400 space-y-0.5">
              {reasoning.estimated_years != null && <div>~{reasoning.estimated_years}y exp</div>}
              {reasoning.skill_score !== undefined && <div>Skill score: {formatPct(reasoning.skill_score)}</div>}
            </div>
          </div>
        </div>
      </div>

      <div className="border-t border-gray-100">
        <button
          onClick={() => onToggleAnalysis()}
          className="w-full flex items-center justify-between px-4 py-2 text-xs text-gray-500 hover:bg-gray-50 transition-colors"
        >
          <span className="flex items-center gap-1">
            <Brain className="w-3 h-3" />
            {isExpanded ? 'Hide' : 'Show'} ranking basis
          </span>
          {isExpanded ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
        </button>

        {isExpanded && (
          <div className="px-4 pb-4 pt-2 space-y-3 border-t border-gray-50">
            <RankingBasis match={match} />

            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div className="bg-gray-50 rounded-lg p-3">
                <h4 className="text-xs font-semibold text-gray-700 mb-2 flex items-center gap-1">
                  <BarChart3 className="w-3 h-3" /> Required Skills Match
                </h4>
                <div className="flex items-center gap-2 mb-1">
                  <div className="flex-1 bg-gray-200 rounded-full h-2">
                    <div className={`h-2 rounded-full ${scoreBg(reasoning.required_score || 0)}`}
                      style={{ width: `${pctValue(reasoning.required_score)}%` }} />
                  </div>
                  <span className="text-xs font-medium">{formatPct(reasoning.required_score)}</span>
                </div>
                <p className="text-xs text-gray-500">{matchedSkills.length} of {(reasoning.matched_required?.length || 0) + (reasoning.missing_required?.length || 0)} matched</p>
              </div>

              <div className="bg-gray-50 rounded-lg p-3">
                <h4 className="text-xs font-semibold text-gray-700 mb-2 flex items-center gap-1">
                  <BarChart3 className="w-3 h-3" /> Optional Skills Match
                </h4>
                <div className="flex items-center gap-2 mb-1">
                  <div className="flex-1 bg-gray-200 rounded-full h-2">
                    <div className={`h-2 rounded-full ${scoreBg(reasoning.optional_score || 0)}`}
                      style={{ width: `${pctValue(reasoning.optional_score)}%` }} />
                  </div>
                  <span className="text-xs font-medium">{formatPct(reasoning.optional_score)}</span>
                </div>
                <p className="text-xs text-gray-500">{optionalSkills.length} optional matched</p>
              </div>

              <div className="bg-gray-50 rounded-lg p-3">
                <h4 className="text-xs font-semibold text-gray-700 mb-2 flex items-center gap-1">
                  <TrendingUp className="w-3 h-3" /> Overall ATS Score
                </h4>
                <div className="flex items-center gap-2">
                  <div className="flex-1 bg-gray-200 rounded-full h-2.5">
                    <div className={`h-2.5 rounded-full ${scoreBg(match.score)}`}
                      style={{ width: `${pct}%` }} />
                  </div>
                  <span className={`text-sm font-bold ${scoreColor(match.score)}`}>{pctLabel}</span>
                </div>
                <p className="text-xs text-gray-500 mt-1">Weighted scoring from the ranking basis above</p>
              </div>

              <div className="bg-gray-50 rounded-lg p-3">
                <h4 className="text-xs font-semibold text-gray-700 mb-2">Match Factors</h4>
                <div className="space-y-1">
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-gray-500">Cross-Encoder</span>
                    <span className="font-medium">{reasoning.used_cross_encoder ? 'Yes' : 'Quick score'}</span>
                  </div>
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-gray-500">Required Skills</span>
                    <span className="font-medium">{formatPct(reasoning.required_score)}</span>
                  </div>
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-gray-500">Optional Skills</span>
                    <span className="font-medium">{formatPct(reasoning.optional_score)}</span>
                  </div>
                  {reasoning.estimated_years != null && (
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-gray-500">Experience</span>
                      <span className="font-medium">{reasoning.estimated_years}y</span>
                    </div>
                  )}
                </div>
              </div>
            </div>

            <div className="bg-green-50 rounded-lg p-3">
              <h4 className="text-xs font-semibold text-green-700 mb-1.5 flex items-center gap-1">
                <CheckCircle2 className="w-3 h-3" /> Why this candidate matched
              </h4>
              <ul className="text-xs text-green-600 space-y-0.5">
                {matchedSkills.length > 0 && (
                  <li>• Matched {matchedSkills.length} required skills: {matchedSkills.join(', ')}</li>
                )}
                {optionalSkills.length > 0 && (
                  <li>• Brings {optionalSkills.length} optional skills: {optionalSkills.join(', ')}</li>
                )}
                {reasoning.estimated_years != null && reasoning.estimated_years > 0 && (
                  <li>• Has ~{reasoning.estimated_years} years of relevant experience</li>
                )}
              </ul>
            </div>

            {missingSkills.length > 0 && (
              <div className="bg-red-50 rounded-lg p-3">
                <h4 className="text-xs font-semibold text-red-600 mb-1.5 flex items-center gap-1">
                  <XCircle className="w-3 h-3" /> Missing Skills
                </h4>
                <div className="flex gap-1 flex-wrap">
                  {missingSkills.map((s: string) => (
                    <span key={s} className="px-2 py-0.5 bg-red-100 text-red-600 rounded text-xs">{s}</span>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

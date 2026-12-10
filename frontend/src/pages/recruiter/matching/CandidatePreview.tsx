import { Download, X } from 'lucide-react';
import api from '../../../api/client';
import type { Candidate, MatchResult } from '../../../types/api';
import RankingBasis from './RankingBasis';
import { formatPct, pctValue, scoreBg, scoreColor } from './presentation';

interface CandidatePreviewProps {
  candidate: Candidate & { match?: MatchResult };
  onClose: () => void;
}

export default function CandidatePreview({ candidate: previewCandidate, onClose }: CandidatePreviewProps) {
  const downloadCv = async (candidateId: string, fullName: string | null) => {
    try {
      const response = await api.get(`/candidates/${candidateId}/cv`, {
        params: { download: true },
        responseType: 'blob',
      });
      const url = window.URL.createObjectURL(new Blob([response.data]));
      const link = document.createElement('a');
      link.href = url;
      const disposition = response.headers?.['content-disposition'] || '';
      const match = disposition.match(/filename="?(.+?)"?$/);
      link.setAttribute('download', match?.[1] || `${fullName || 'CV'}.pdf`);
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
    } catch {
      alert('Download not available.');
    }
  };

  const previewMissingSkills = previewCandidate.match?.reasoning?.missing_required ?? [];
  const previewMatchedSkills = previewCandidate.match?.reasoning?.matched_required ?? [];

  return (
    <div className="fixed inset-0 bg-black/40 z-50 flex items-center justify-center p-4"
      onClick={() => onClose()}>
      <div className="bg-white rounded-xl shadow-xl w-full max-w-2xl max-h-[85vh] flex flex-col"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between p-5 border-b">
          <div>
            <h2 className="text-lg font-bold text-gray-900">{previewCandidate.full_name || 'Unknown'}</h2>
            <p className="text-sm text-gray-500">{previewCandidate.email}</p>
          </div>
          <div className="flex items-center gap-2">
            <button onClick={() => downloadCv(previewCandidate.candidate_id, previewCandidate.full_name)}
              className="flex items-center gap-1 px-3 py-2 border rounded-lg hover:bg-blue-50 text-blue-600 text-sm">
              <Download className="w-4 h-4" /> CV
            </button>
            <button onClick={() => onClose()}
              className="p-2 hover:bg-gray-100 rounded-lg">
              <X className="w-5 h-5 text-gray-500" />
            </button>
          </div>
        </div>
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {previewCandidate.match && (
            <div className="bg-blue-50 rounded-lg p-4">
              <div className="flex items-center justify-between mb-2">
                <span className="text-sm font-semibold text-blue-800">ATS Match Score</span>
                <span className={`text-2xl font-bold ${scoreColor(previewCandidate.match.score)}`}>
                  {formatPct(previewCandidate.match.score)}
                </span>
              </div>
              <div className="w-full bg-blue-100 rounded-full h-2.5 mb-3">
                <div className={`h-2.5 rounded-full ${scoreBg(previewCandidate.match.score)}`}
                  style={{ width: `${pctValue(previewCandidate.match.score)}%` }} />
              </div>
              <div className="grid grid-cols-2 gap-3 text-sm">
                <div><span className="text-gray-500">Rank:</span> <span className="font-medium">#{previewCandidate.match.reasoning?.rank || '-'}</span></div>
                <div><span className="text-gray-500">Experience:</span> <span className="font-medium">{previewCandidate.match.reasoning?.estimated_years != null ? `${previewCandidate.match.reasoning.estimated_years}y` : 'Unknown'}</span></div>
                <div><span className="text-gray-500">Required Skills:</span> <span className="font-medium">{formatPct(previewCandidate.match.reasoning?.required_score)}</span></div>
                <div><span className="text-gray-500">Optional Skills:</span> <span className="font-medium">{formatPct(previewCandidate.match.reasoning?.optional_score)}</span></div>
              </div>
            </div>
          )}
          {previewCandidate.match && <RankingBasis match={previewCandidate.match} compact />}
          <div>
            <h3 className="text-sm font-semibold text-gray-700 mb-2">Skills</h3>
            <div className="flex gap-1.5 flex-wrap">
              {(previewCandidate.skills || []).map((s: string) => (
                <span key={s} className="px-2.5 py-1 bg-blue-50 text-blue-700 rounded-lg text-xs font-medium">{s}</span>
              ))}
            </div>
          </div>
          {previewMissingSkills.length > 0 && (
            <div>
              <h3 className="text-sm font-semibold text-red-600 mb-2">Missing Skills</h3>
              <div className="flex gap-1.5 flex-wrap">
                {previewMissingSkills.map((s) => (
                  <span key={s} className="px-2.5 py-1 bg-red-50 text-red-600 rounded-lg text-xs">{s}</span>
                ))}
              </div>
            </div>
          )}
          {previewMatchedSkills.length > 0 && (
            <div>
              <h3 className="text-sm font-semibold text-green-600 mb-2">Matched Skills</h3>
              <div className="flex gap-1.5 flex-wrap">
                {previewMatchedSkills.map((s) => (
                  <span key={s} className="px-2.5 py-1 bg-green-50 text-green-600 rounded-lg text-xs">{s}</span>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

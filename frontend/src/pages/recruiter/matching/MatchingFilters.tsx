import { useEffect, useRef, useState } from 'react';
import { ChevronDown, Filter, GitCompare, Loader2, Search, X } from 'lucide-react';
import type { ApiParams, Job, SkillCategory } from '../../../types/api';

interface MatchingFiltersProps {
  jobs: Job[];
  selectedJobId: string;
  skillCategories: SkillCategory;
  loading: boolean;
  savedLoading: boolean;
  onJobChange: (jobId: string) => void;
  onMatch: (params: ApiParams) => Promise<void>;
}

export default function MatchingFilters({ jobs, selectedJobId, skillCategories, loading, savedLoading, onJobChange, onMatch }: MatchingFiltersProps) {
  const [search, setSearch] = useState('');
  const [selectedSkills, setSelectedSkills] = useState<string[]>([]);
  const [showSkillPicker, setShowSkillPicker] = useState(false);
  const [minYears, setMinYears] = useState<number | ''>('');
  const [maxYears, setMaxYears] = useState<number | ''>('');
  const [skillLogic, setSkillLogic] = useState<'and' | 'or'>('and');
  const [enableCrossEncoder, setEnableCrossEncoder] = useState(false);
  const [educationSearch, setEducationSearch] = useState('');
  const [university, setUniversity] = useState('');
  const [degree, setDegree] = useState('');
  const [showAdvancedFilters, setShowAdvancedFilters] = useState(false);
  const skillPickerRef = useRef<HTMLDivElement>(null);
  const selectedJob = jobs.find((job) => job.job_id === selectedJobId);
  const hasFilters = Boolean(search || selectedSkills.length > 0 || minYears !== '' || maxYears !== '' || educationSearch || university || degree);

  useEffect(() => {
    const handleClick = (e: MouseEvent) => {
      if (skillPickerRef.current && !skillPickerRef.current.contains(e.target as Node)) {
        setShowSkillPicker(false);
      }
    };
    document.addEventListener('mousedown', handleClick);
    return () => document.removeEventListener('mousedown', handleClick);
  }, []);

  const clearFilters = () => {
    setSearch('');
    setSelectedSkills([]);
    setSkillLogic('and');
    setMinYears('');
    setMaxYears('');
    setEducationSearch('');
    setUniversity('');
    setDegree('');
    setEnableCrossEncoder(false);
  };

  const toggleSkill = (skill: string) => {
    setSelectedSkills((prev) =>
      prev.includes(skill) ? prev.filter((s) => s !== skill) : [...prev, skill]
    );
  };

  const handleMatch = () => {
    const params: ApiParams = { cross_encoder_top_k: enableCrossEncoder ? 5 : 0 };
    if (search) params.search = search;
    if (selectedSkills.length > 0) { params.skills = selectedSkills.join(','); params.skill_logic = skillLogic; }
    if (minYears !== '') params.min_years = Number(minYears);
    if (maxYears !== '') params.max_years = Number(maxYears);
    if (educationSearch) params.education_search = educationSearch;
    if (university) params.university = university;
    if (degree) params.degree = degree;
    return onMatch(params);
  };

  return (
    <div className="bg-white rounded-xl shadow-sm border p-6 mb-4">
      <div className="flex gap-3 mb-4">
        <select value={selectedJobId} onChange={(e) => onJobChange(e.target.value)}
          className="flex-1 px-3 py-2 border rounded-lg focus:ring-2 focus:ring-blue-500 outline-none bg-white">
          <option value="">-- Select a Job --</option>
          {jobs.map((job) => (
            <option key={job.job_id} value={job.job_id}>
              {job.title || 'Untitled'} ({job.seniority || 'any'})
            </option>
          ))}
        </select>
      </div>

      {selectedJob && (
        <div className="text-sm text-gray-600 bg-gray-50 rounded-lg p-3 mb-4">
          <div className="flex items-center gap-2">
            <span className="font-medium">{selectedJob.title}</span>
            {selectedJob.seniority && <span className="px-2 py-0.5 bg-blue-100 text-blue-700 rounded text-xs">{selectedJob.seniority}</span>}
          </div>
          <div className="flex gap-2 mt-2 flex-wrap">
            {(selectedJob.required_skills || []).map((s: string) => (
              <span key={s} className="px-2 py-0.5 bg-blue-50 text-blue-700 rounded text-xs">{s}</span>
            ))}
          </div>
        </div>
      )}

      {/* ── Filters (same as Candidates page) ── */}
      <div className="flex gap-3 flex-wrap items-start">
        <div className="flex-1 min-w-[200px] relative">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400" />
          <input value={search} onChange={(e) => setSearch(e.target.value)}
            placeholder="Search by name or email..."
            className="w-full pl-9 pr-3 py-2 border rounded-lg focus:ring-2 focus:ring-blue-500 outline-none" />
        </div>

        <div className="relative" ref={skillPickerRef}>
          <button type="button" onClick={() => setShowSkillPicker(!showSkillPicker)}
            className="flex items-center gap-2 px-3 py-2 border rounded-lg hover:bg-gray-50 text-sm">
            <Filter className="w-4 h-4" />
            Skills {selectedSkills.length > 0 && `(${selectedSkills.length})`}
            <ChevronDown className="w-3 h-3" />
          </button>
          {showSkillPicker && (
            <div className="fixed md:absolute top-auto md:top-full left-0 mt-1 w-full md:w-96 bg-white border rounded-xl shadow-lg z-50 p-4 max-h-96 overflow-y-auto">
              <div className="flex justify-between items-center mb-3">
                <p className="text-sm font-medium text-gray-700">Filter by Skills</p>
                {selectedSkills.length > 0 && (
                  <button type="button" onClick={() => setSelectedSkills([])}
                    className="text-xs text-blue-600 hover:underline">Clear all</button>
                )}
              </div>
              <div className="flex items-center gap-2 mb-3 text-xs">
                <span className="text-gray-500">Logic:</span>
                <button type="button" onClick={() => setSkillLogic('and')}
                  className={`px-2 py-0.5 rounded ${skillLogic === 'and' ? 'bg-blue-600 text-white' : 'bg-gray-100 text-gray-600'}`}>AND</button>
                <button type="button" onClick={() => setSkillLogic('or')}
                  className={`px-2 py-0.5 rounded ${skillLogic === 'or' ? 'bg-blue-600 text-white' : 'bg-gray-100 text-gray-600'}`}>OR</button>
              </div>
              {Object.entries(skillCategories).map(([category, skills]) => (
                <div key={category} className="mb-3">
                  <p className="text-xs font-semibold text-gray-500 uppercase mb-1">{category}</p>
                  <div className="flex gap-1 flex-wrap">
                    {skills.map((skill) => (
                      <button key={skill} type="button" onClick={() => toggleSkill(skill)}
                        className={`px-2 py-0.5 rounded text-xs border transition-colors ${
                          selectedSkills.includes(skill)
                            ? 'bg-blue-600 text-white border-blue-600'
                            : 'bg-white text-gray-600 border-gray-200 hover:border-blue-300'
                        }`}>{skill}</button>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="flex items-center gap-2">
          <input value={minYears} onChange={(e) => setMinYears(e.target.value ? Number(e.target.value) : '')}
            type="number" min={0} step="any" placeholder="Min yrs"
            className="w-24 px-3 py-2 border rounded-lg focus:ring-2 focus:ring-blue-500 outline-none" />
          <span className="text-gray-400 text-sm">to</span>
          <input value={maxYears} onChange={(e) => setMaxYears(e.target.value ? Number(e.target.value) : '')}
            type="number" min={0} step="any" placeholder="Max yrs"
            className="w-24 px-3 py-2 border rounded-lg focus:ring-2 focus:ring-blue-500 outline-none" />
        </div>

        <button type="button" onClick={() => setShowAdvancedFilters(!showAdvancedFilters)}
          className={`flex items-center gap-1 px-3 py-2 border rounded-lg text-sm transition-colors ${
            showAdvancedFilters ? 'bg-blue-50 border-blue-200 text-blue-600' : 'hover:bg-gray-50 text-gray-600'
          }`}>
          <Filter className="w-4 h-4" />
          Advanced
          <ChevronDown className="w-3 h-3" />
        </button>

        {hasFilters && (
          <button type="button" onClick={clearFilters}
            className="flex items-center gap-1 px-3 py-2 border rounded-lg hover:bg-gray-50 text-gray-600 text-sm">
            <X className="w-4 h-4" /> Clear
          </button>
        )}

        <label className="flex items-center gap-1.5 text-xs text-gray-500 cursor-pointer select-none">
          <input type="checkbox" checked={enableCrossEncoder}
            onChange={(e) => setEnableCrossEncoder(e.target.checked)}
            className="rounded accent-blue-600" />
          Enable LLM deep rerank (slower)
        </label>
      </div>

      {showAdvancedFilters && (
        <div className="flex gap-3 flex-wrap items-start mt-4 pt-4 border-t border-gray-100">
          <div className="flex-1 min-w-[180px]">
            <label className="text-xs text-gray-500 mb-1 block">Education</label>
            <input value={educationSearch} onChange={(e) => setEducationSearch(e.target.value)}
              placeholder="Search education..."
              className="w-full px-3 py-2 border rounded-lg focus:ring-2 focus:ring-blue-500 outline-none text-sm" />
          </div>
          <div className="flex-1 min-w-[180px]">
            <label className="text-xs text-gray-500 mb-1 block">University</label>
            <input value={university} onChange={(e) => setUniversity(e.target.value)}
              placeholder="Filter by university..."
              className="w-full px-3 py-2 border rounded-lg focus:ring-2 focus:ring-blue-500 outline-none text-sm" />
          </div>
          <div className="flex-1 min-w-[180px]">
            <label className="text-xs text-gray-500 mb-1 block">Degree</label>
            <input value={degree} onChange={(e) => setDegree(e.target.value)}
              placeholder="Filter by degree..."
              className="w-full px-3 py-2 border rounded-lg focus:ring-2 focus:ring-blue-500 outline-none text-sm" />
          </div>
        </div>
      )}

      <button onClick={handleMatch} disabled={loading || savedLoading || !selectedJobId}
        className="mt-4 w-full flex items-center justify-center gap-2 px-4 py-3 bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50 text-sm font-medium">
        {loading || savedLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <GitCompare className="w-4 h-4" />}
        {loading ? 'Matching...' : savedLoading ? 'Loading saved matches...' : hasFilters ? 'Run Match with Filters' : 'Run Match'}
      </button>
    </div>
  );
}

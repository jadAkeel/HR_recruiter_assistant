import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

let server;
let RankingBasis;
let MatchCard;
let CandidatePreview;
let MatchingFilters;

before(async () => {
  // Compile the real TSX components without starting an HTTP server or browser.
  server = await createServer({ server: { middlewareMode: true, hmr: false, watch: null } });
  [RankingBasis, MatchCard, CandidatePreview, MatchingFilters] = await Promise.all(
    ['RankingBasis', 'MatchCard', 'CandidatePreview', 'MatchingFilters'].map(async (name) => (
      await server.ssrLoadModule(`/src/pages/recruiter/matching/${name}.tsx`)
    ).default),
  );
});

after(async () => {
  await server?.close();
});

const match = {
  candidate_id: 'synthetic-candidate',
  candidate_name: 'Alex Example',
  candidate_email: 'alex@example.com',
  candidate_skills: ['python', 'docker'],
  score: 0.85,
  reasoning: {
    required_score: 1,
    optional_score: 0.5,
    semantic_score: 0.8,
    years_score: 0.4,
    matched_required: ['python'],
    missing_required: ['postgresql'],
    matched_optional: ['docker'],
  },
};

const render = (component, props) => renderToStaticMarkup(createElement(component, props));

test('ranking basis keeps the legacy weighted breakdown when saved contributions are absent', () => {
  const html = render(RankingBasis, { match });
  for (const text of ['85.0% final', '+55.0 pts', '+10.0 pts', '+12.0 pts', '+2.0 pts', '55.0% weight']) {
    assert.ok(html.includes(text), text);
  }
});

test('ranking basis displays server contributions, penalties and required-skill caps', () => {
  const html = render(RankingBasis, { match: { ...match, reasoning: {
    ...match.reasoning,
    score_contributions: { semantic: 0.09 },
    score_weights: { semantic: 0.2 },
    score_penalties: { cross_encoder_adjustment: 0.03 },
    pre_cap_score: 0.93,
    score_cap: 0.85,
    score_cap_reason: 'Limited by required-skill coverage.',
  } } });
  for (const text of ['+9.0 pts', '20.0% weight', '-3.0%', '93.0%', '85.0%', 'Limited by required-skill coverage.']) {
    assert.ok(html.includes(text), text);
  }
  assert.ok(!html.includes('+55.0 pts'));
});

test('saved match cards remain useful when the candidate list has no corresponding record', () => {
  const html = render(MatchCard, { match, position: 2, isExpanded: true, onToggleAnalysis() {}, onPreview() {} });
  for (const text of ['Alex Example', 'alex@example.com', '85.0%', 'Ranking basis', 'postgresql', 'docker']) {
    assert.ok(html.includes(text), text);
  }
  assert.ok(html.includes('Hide ranking basis'));
});

test('candidate preview includes the same ranking explanation and original CV action', () => {
  const html = render(CandidatePreview, { candidate: {
    candidate_id: match.candidate_id,
    full_name: match.candidate_name,
    email: match.candidate_email,
    skills: match.candidate_skills,
    match,
  }, onClose() {} });
  for (const text of ['Alex Example', 'ATS Match Score', 'Ranking basis', 'Missing Skills', 'Matched Skills', '> CV</button>']) {
    assert.ok(html.includes(text), text);
  }
});

test('matching controls prevent runs without a selected job and while saved matches load', () => {
  const props = { jobs: [{ job_id: 'job', title: 'Backend Engineer', required_skills: ['python'] }],
    selectedJobId: '', skillCategories: {}, loading: false, savedLoading: false, onJobChange() {}, async onMatch() {} };
  assert.match(render(MatchingFilters, props), /<button disabled=""[^>]*>/);
  const ready = render(MatchingFilters, { ...props, selectedJobId: 'job' });
  assert.ok(ready.includes('Backend Engineer'));
  assert.ok(!ready.includes('disabled=""'));
  const loading = render(MatchingFilters, { ...props, selectedJobId: 'job', savedLoading: true });
  assert.match(loading, /<button disabled=""[^>]*>/);
  assert.ok(loading.includes('Loading saved matches...'));
});

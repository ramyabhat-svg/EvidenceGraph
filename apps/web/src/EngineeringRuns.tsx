import { useState } from 'react';
import type { FormEvent } from 'react';
import { anchorLabel, request } from './api';
import type { Run, Trace } from './api';

type InspectionClaim = Trace & {
  verdict: Trace['verdict'] & { confidence: number | null; explanation: string[]; policy_inputs: unknown };
  scientific_checks: unknown[];
};
type Inspection = Run & {
  document_name: string;
  error_code: string | null;
  model_versions: Record<string, unknown>;
  claims: InspectionClaim[];
};

function Fields({value}: {value: unknown}) {
  if (Array.isArray(value)) {
    return value.length ? <ol>{value.map((item, index) =>
      <li key={index}><Fields value={item} /></li>)}</ol> : <>None</>;
  }
  if (value && typeof value === 'object') {
    const entries = Object.entries(value);
    return entries.length ? <dl>{entries.map(([key, item]) => <div key={key}>
      <dt>{key.replaceAll('_', ' ')}</dt><dd><Fields value={item} /></dd>
    </div>)}</dl> : <>None</>;
  }
  return <>{value == null ? 'Unavailable' : String(value)}</>;
}

export function EngineeringRuns() {
  const [run, setRun] = useState<Inspection>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const id = String(new FormData(event.currentTarget).get('run_id')).trim();
    setRun(undefined);
    if (!/^(?:[a-f\d]{8}|[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12})$/i.test(id)) {
      setError('Enter the 8-character ID from Analysis runs or the full run ID.');
      return;
    }
    setError('');
    setLoading(true);
    try {
      setRun(await request<Inspection>('/run-inspection/' + id));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not load the run.');
    } finally {
      setLoading(false);
    }
  }

  return <div className="run-inspector">
    <header className="heading"><h1>Inspect a run</h1></header>
    <form className="field-sheet" onSubmit={submit}>
      <label>Analysis run ID<input name="run_id" required spellCheck={false} /></label>
      <small>Use the 8-character ID shown in Analysis runs or paste the full run ID.</small>
      <div><button disabled={loading}>{loading ? 'Loading...' : 'Inspect run'}</button></div>
      {error && <p className="error" role="alert">{error}</p>}
    </form>
    {run && <section aria-label="Run results">
      <h2>{run.document_name}</h2>
      <p><span className="status" data-status={run.status}>{run.status}</span>{' '}
        {run.claims.length} saved {run.claims.length === 1 ? 'verdict' : 'verdicts'}</p>
      {run.error_code && <p className="error">Run error {run.error_code}</p>}
      <details className="evidence"><summary>Run details and settings</summary>
        <Fields value={{run_id: run.run_id, document_id: run.document_id,
          started: run.started_at, finished: run.completed_at, policy_version: run.policy_version,
          model_versions: run.model_versions, configuration: run.configuration,
          input_hashes: run.input_hashes}} />
      </details>
      {run.claims.length === 0 && <p>This run has no saved verdicts.</p>}
      {run.claims.map(claim => <article className="evidence" key={claim.claim_id}>
        <h2>{claim.claim_text}</h2>
        <p><span className="status" data-status={claim.verdict.verdict_status}>
          {claim.verdict.verdict_status}</span>{' '}{claim.verdict.reason}</p>
        <p>Decision confidence {claim.verdict.confidence ?? 'Unavailable'} · Extraction confidence {claim.extraction_confidence}</p>
        <p>Claim source · {anchorLabel(claim.source_anchor)}</p>
        {!!claim.verdict.explanation?.length && <ul>{claim.verdict.explanation.map((line, index) =>
          <li key={index}>{line}</li>)}</ul>}
        <h3>Evidence and checks</h3>
        {claim.retrieved_evidence.length === 0 && <p>No evidence was saved for this claim.</p>}
        {claim.retrieved_evidence.map(item => <details className="evidence" key={item.evidence_id}>
          <summary>{item.retrieval_rank != null && <>Rank {item.retrieval_rank} · </>}
            {anchorLabel(item.source_anchor)}</summary>
          <blockquote>{item.evidence_text}</blockquote>
          <Fields value={{evidence_id: item.evidence_id, document_id: item.document_id,
            bm25_score: item.bm25_score, bm25_rank: item.bm25_rank,
            dense_score: item.dense_score, dense_rank: item.dense_rank,
            rrf_score: item.rrf_score, reranker_score: item.reranker_score}} />
          <h4>Numeric comparisons</h4>
          <Fields value={claim.numeric_checks.filter(check => check.evidence_id === item.evidence_id)} />
          <h4>Text comparison</h4>
          <Fields value={claim.nli_results.filter(check => check.evidence_id === item.evidence_id)} />
        </details>)}
        <details className="evidence"><summary>Claim inputs, decision details and review history</summary>
          <Fields value={{claim_id: claim.claim_id, claim_type: claim.claim_type,
            extraction_method: claim.extraction_method, numeric_slots: claim.numeric_slots,
            scientific_checks: claim.scientific_checks, policy_inputs: claim.verdict.policy_inputs,
            review_history: claim.review_history}} />
        </details>
      </article>)}
    </section>}
  </div>;
}

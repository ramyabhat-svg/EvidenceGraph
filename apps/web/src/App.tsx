import { VerificationSettings } from './VerificationSettings';
import { useEffect, useRef, useState } from 'react';
import type { DragEvent, FormEvent, ReactNode } from 'react';
import { anchorLabel, apiBase, engineeringEnabled, post, request, uploadPaper, validateFiles, verdicts } from './api';
import type { Claim, Document, Project, Review, Run, Trace } from './api';
import { EngineeringRuns } from './EngineeringRuns';
import { DocumentTable, EvidenceLocation, Overview, PdfViewer, errorExplanation, pdfUrl,
  SourceDrawerProvider, SourceLink } from './projectTools';
import type { OverviewData, ProjectClaim, Source } from './projectTools';
import './style.css';

const route = () => window.location.hash.slice(1).split('?')[0].split('/').filter(Boolean);
const projectPath = (id: string) => '#/projects/' + id;
const message = (error: unknown) => error instanceof Error ? error.message : String(error);
const date = (value: string | null) => value ? new Date(value).toLocaleString() : 'â€”';

function useResource<T>(path: string | null, polling?: (value: T) => boolean): {data?: T; error?: string} {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: string }>({path: null});
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const load = async () => {
      try {
        const data = await request<T>(path, {signal: controller.signal});
        if (controller.signal.aborted) return;
        setState({path, data});
        if (polling?.(data)) timer = setTimeout(load, 5000);
      } catch (error) {
        if (controller.signal.aborted) return;
        setState(previous => ({path, data: previous.path === path ? previous.data : undefined, error: message(error)}));
        if (polling) timer = setTimeout(load, 10000);
      }
    };
    void load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [path, polling]);
  return state.path === path ? state : {};
}

function Status({value}: {value: string}) {
  return <span className="status" data-status={value}>{value}</span>;
}

function Heading({title, children}: {title: string; children?: ReactNode}) {
  return <header className="heading"><h1>{title}</h1>{children}</header>;
}

function Loading({error}: {error?: string}) {
  return error ? <p className="error" role="alert">{error}</p> : <p role="status">Loadingâ€¦</p>;
}

function Upload({project}: {project?: Project}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [selectedProject, setSelectedProject] = useState(project);
  const [projectName, setProjectName] = useState(project?.name ?? '');
  const [pdf, setPdf] = useState<File>();
  const [companion, setCompanion] = useState<File>();
  const [progress, setProgress] = useState<number | null>(null);
  const [dragging, setDragging] = useState(false);
  function drop(event: DragEvent<HTMLElement>) {
    event.preventDefault();
    setDragging(false);
    if (busy) return;
    const files = Array.from(event.dataTransfer.files);
    const papers = files.filter(file => /\.pdf$/i.test(file.name));
    const tables = files.filter(file => /\.csv$/i.test(file.name));
    if (papers.length > 1 || tables.length > 1 || papers.length + tables.length !== files.length) {
      setError('Drop one PDF and, optionally, one CSV.');
      return;
    }
    setError('');
    if (papers[0]) setPdf(papers[0]);
    if (tables[0]) setCompanion(tables[0]);
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    if (!pdf) return;
    const invalid = validateFiles(pdf, companion);
    if (invalid) { setError(invalid); return; }
    setError('');
    setBusy(true);
    setProgress(null);
    try {
      const target = selectedProject ?? await request<Project>('/projects', post({
        name: String(fields.get('project_name')).trim(),
      }));
      setSelectedProject(target);
      const data = new FormData();
      data.set('pdf_file', pdf);
      if (companion) data.set('csv_file', companion);
      const name = String(fields.get('document_name') ?? '').trim();
      if (name) data.set('document_name', name);
      await uploadPaper('/projects/' + target.project_id + '/documents', data, setProgress);
      window.location.hash = projectPath(target.project_id);
    } catch (failure) { setError(message(failure)); }
    finally { setBusy(false); }
  }
  return <><Heading title="Add new" /><div className="upload-grid">
    <form onSubmit={submit} className="field-sheet">
      <label>Project name<input name="project_name" required readOnly={!!selectedProject}
        value={projectName} onChange={event => setProjectName(event.target.value)} maxLength={255} /></label>
      <label>Document title <small>optional</small><input name="document_name" /></label>
        <section aria-label="Drop PDF or CSV files" className={dragging ? 'file-drop dragging' : 'file-drop'}
        onDragOver={event => { event.preventDefault(); if (!busy) setDragging(true); }}
        onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setDragging(false); }}
        onDrop={drop}>
        <p>Drop a PDF and optional CSV here, or choose files.</p>
        <label className="file">Research paper <small>PDF · up to 50 MB</small>
          <input name="pdf_file" type="file" accept=".pdf" disabled={busy} onChange={event => setPdf(event.target.files?.[0])} />
        </label>
        {pdf && <small>Selected PDF · {pdf.name}</small>}
        <label className="file">Companion data <small>CSV · optional · up to 5 MB</small>
          <input name="csv_file" type="file" accept=".csv" disabled={busy} onChange={event => setCompanion(event.target.files?.[0])} />
        </label>
        {companion && <small>Selected CSV · {companion.name} <button type="button" className="text-button"
          disabled={busy} onClick={() => setCompanion(undefined)}>Remove</button></small>}
      </section>
      {busy && <div role="status">
        <label>Upload progress <progress max="100" value={progress ?? undefined} /></label>
        <small>{progress === 100 ? 'Files sent. Waiting for the server to queue analysis.' :
          progress === null ? 'Preparing upload…' : progress + '% uploaded'}</small>
      </div>}
      {error && <p role="alert" className="error">{error}</p>}
      <button disabled={busy || !projectName.trim() || !pdf}>{busy ? 'Submitting…' : 'Submit for analysis'}</button>
    </form>
    <aside className="margin-note"><h2>Source notes</h2><p>Choose a text-based PDF. A companion CSV can supply values from the paperâ€™s tables.</p><p>Analysis starts after upload. Each extracted claim links back to its source location.</p></aside>
  </div></>;
}

const hasActiveDocuments = (value: {documents: Document[]}) =>
  value.documents.some(document => ['queued', 'processing'].includes(document.status));

function Documents({project}: {project: Project}) {
  const id = project.project_id;
  const result = useResource<{documents: Document[]}>('/projects/' + id + '/documents', hasActiveDocuments);
  const documentStatus = result.data?.documents.map(doc => doc.document_id + ':' + doc.status).join(',') ?? '';
  const overview = useResource<OverviewData>(engineeringEnabled ?
    '/projects/' + id + '/overview?documents=' + encodeURIComponent(documentStatus) : null);
  const [showSettings, setShowSettings] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  async function deleteProject() {
    setDeleting(true);
    setDeleteError('');
    try {
      await request('/projects/' + id, {method: 'DELETE'});
      window.location.hash = '/projects';
      window.location.reload();
    } catch (failure) {
      setDeleteError(message(failure));
      setDeleting(false);
    }
  }
  return <><Heading title={project.name}>
      <div className="project-actions">
        <a className="button secondary-button" href={projectPath(id) + '/runs'}>Analysis runs</a>
        <a className="button" href={projectPath(id) + '/upload'}>Add new</a>
        {engineeringEnabled && <>
          <button className="secondary-button" aria-expanded={showSettings}
            onClick={() => setShowSettings(!showSettings)}>Verification settings</button>
          <button className="danger-button" onClick={() => setConfirmDelete(true)}>Delete project</button>
        </>}
      </div>
    </Heading>
    {showSettings && <VerificationSettings project={id} documents={result.data?.documents ?? []}
      close={() => setShowSettings(false)} />}
    {confirmDelete && <section className="delete-confirmation" aria-labelledby="delete-title">
      <h2 id="delete-title">Delete {project.name}?</h2>
      <p>The project will disappear from the workspace. Queued work will stop, and any work already running may finish in the background. Stored files and records are retained.</p>
      {deleteError && <p role="alert" className="error">{deleteError}</p>}
      <div className="project-actions">
        <button className="secondary-button" disabled={deleting} onClick={() => setConfirmDelete(false)}>Cancel</button>
        <button className="danger-button" disabled={deleting} onClick={deleteProject}>{deleting ? 'Deletingâ€¦' : 'Delete project'}</button>
      </div>
    </section>}
    {overview.data ? <Overview data={overview.data} project={id} /> :
      engineeringEnabled && <Loading error={overview.error} />}
    {!result.data ? <Loading error={result.error} /> : <DocumentTable documents={result.data.documents} project={id} />}
  </>;
}

function Pagination({page, total, setPage}: {page: number; total: number; setPage: (value: number) => void}) {
  const pages = Math.max(1, Math.ceil(total / 20));
  return <nav className="pagination" aria-label="Pagination"><button disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
    <span>Page {page} of {pages} · {total} total</span>
    <button disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button></nav>;
}

const isActive = (document: Document) => ['queued', 'processing'].includes(document.status);

function Claims({project, id}: {project: string; id: string}) {
  const [rerunError, setRerunError] = useState('');
  const [rerunning, setRerunning] = useState(false);
  async function rerun() {
    setRerunning(true);
    setRerunError('');
    try {
      await request('/documents/' + id + '/analyze', {method: 'POST'});
      window.location.reload();
    } catch (failure) {
      setRerunError(message(failure));
      setRerunning(false);
    }
  }
  const [filter, setFilter] = useState('');
  const [page, setPage] = useState(1);
  const path = '/documents/' + id;
  const document = useResource<Document>(path, isActive);
  const result = useResource<{total: number; claims: Claim[]}>(
    document.data?.status === 'complete' ? path + '/claims?page=' + page +
      (filter ? '&status=' + encodeURIComponent(filter) : '') : null);
  if (!document.data) return <Loading error={document.error} />;
  return <><Heading title={document.data.display_name}><Status value={document.data.status} />
      {engineeringEnabled && ['complete', 'error'].includes(document.data.status) &&
        <button disabled={rerunning} onClick={rerun}>{document.data.status === 'error' ? 'Retry analysis' : 'Run again'}</button>}
    </Heading>
    {engineeringEnabled && <div className="project-actions">
      <a href={projectPath(project) + '/pdf/' + id}>Open original PDF</a>
      <a href={pdfUrl(id) + '?download=true'}>Download original PDF</a>
    </div>}
    {rerunError && <p role="alert">{rerunError}</p>}
    {document.data.status === 'complete' && document.data.error_message &&
      <p role="status">Companion CSV could not be used. {errorExplanation(document.data.error_message)}</p>}
    {document.data.status !== 'complete' ? <p role="status">{document.data.progress_message} {document.data.error_message && errorExplanation(document.data.error_message)}</p> :
    <><div className="toolbar"><h2>Extracted claims</h2><label>Verdict <select value={filter}
      onChange={event => {setFilter(event.target.value); setPage(1);}}>
      <option value="">All verdicts</option>{verdicts.map(value => <option key={value}>{value}</option>)}
    </select></label></div>
    {!result.data ? <Loading error={result.error} /> : <>
      {result.data.claims.length === 0 && <p>No claims match this view.</p>}
      <ol className="ledger">{result.data.claims.map(claim => <li key={claim.claim_id}>
        <div><a className="claim-link" href={projectPath(project) + '/claims/' + claim.claim_id}>{claim.claim_text}</a>
          <small>{claim.claim_type} · {anchorLabel(claim.source_anchor)}</small></div><Status value={claim.verdict_status} />
      </li>)}</ol><Pagination page={page} total={result.data.total} setPage={setPage} /></>}</>}
  </>;
}

function ReviewForm({id, runId, onReview}: {id: string; runId: string; onReview: (review: Review) => void}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const note = String(data.get('note')).trim();
    if (!note) { setError('Enter a note explaining your decision.'); return; }
    setBusy(true);
    setError('');
    try {
      const review = await request<Review>('/claims/' + id + '/reviews', post({
        run_id: runId, reviewer_id: data.get('reviewer_id'), override_verdict: data.get('override_verdict'),
        note, flag_for_rerun: data.has('flag_for_rerun'),
      }));
      onReview(review); form.reset();
    } catch (failure) { setError(message(failure)); }
    finally { setBusy(false); }
  }
  return <form className="field-sheet review-form" onSubmit={submit}>
    <h2>Record a review</h2><label>Reviewer ID<input name="reviewer_id" required /></label>
    <label>Override verdict<select name="override_verdict">{verdicts.map(value => <option key={value}>{value}</option>)}</select></label>
    <label>Rationale<textarea name="note" required rows={4} /></label>
    <label className="checkbox"><input name="flag_for_rerun" type="checkbox" /> Flag for rerun</label>
    {error && <p className="error" role="alert">{error}</p>}
    <button disabled={busy}>{busy ? 'Savingâ€¦' : 'Save review'}</button>
  </form>;
}

function Detail({id, project}: {id: string; project: string}) {
  const result = useResource<Trace>('/claims/' + id);
  const [added, setAdded] = useState<Review[]>([]);
  if (!result.data) return <Loading error={result.error} />;
  return <ClaimRecord trace={result.data} project={project}
    addedReviews={added} onReview={review => setAdded(previous => [review, ...previous])} />;
}

export function ClaimRecord({trace, project, addedReviews = [], onReview}: {
  trace: Trace; project: string; addedReviews?: Review[]; onReview: (review: Review) => void;
}) {
  const reviews = [...addedReviews, ...trace.review_history];
  return <><Heading title="Claim record"><a href={projectPath(project) + '/documents/' + trace.document_id}>Back to claims</a></Heading>
    <div className="detail-grid"><div>
      <section><h2>Extracted claim</h2><blockquote>{trace.claim_text}</blockquote>
        <p className="annotation">{anchorLabel(trace.source_anchor)} · {trace.claim_type} · {trace.extraction_method} · confidence {trace.extraction_confidence}</p>
        {engineeringEnabled && trace.source_anchor.page != null && <SourceLink project={project}
          document={trace.document_id} anchor={trace.source_anchor} passage={trace.claim_text}
          title="Claim source">Open claim source</SourceLink>}
      </section>
      <section><h2>Numeric slots</h2>{trace.numeric_slots?.length ? trace.numeric_slots.map((slot, index) =>
        <dl key={index} className="facts">{Object.entries(slot).filter(([, value]) => value !== null)
          .map(([key, value]) => <div key={key}><dt>{key.replaceAll('_', ' ')}</dt><dd>{String(value)}</dd></div>)}</dl>) :
        <p>No numeric slots.</p>}</section>
      <section><h2>Evidence and checks</h2>{trace.retrieved_evidence.length === 0 && <p>No evidence candidates.</p>}
        {trace.retrieved_evidence.map(item => <article key={item.evidence_id} className="evidence">
          <small>{item.retrieval_rank != null && `Retrieval rank ${item.retrieval_rank} · `}{anchorLabel(item.source_anchor)}</small><p>{item.evidence_text}</p>
          {engineeringEnabled && item.document_id && <div className="evidence-links">
            <SourceLink project={project} document={item.document_id} anchor={item.source_anchor}
              passage={item.evidence_text} title="Evidence source">Open evidence source</SourceLink>
            {item.source_anchor.element_type.startsWith('table') && /^Table\s/i.test(item.evidence_text) && item.evidence_text.includes(' | ') &&
              <SourceLink project={project} document={item.document_id}
                anchor={{...item.source_anchor, anchor_id: undefined}} passage={item.evidence_text.split(' | ')[0]}
                title="Table caption">Find table caption</SourceLink>}
          </div>}
          {[['BM25', item.bm25_score], ['Dense', item.dense_score], ['RRF', item.rrf_score ?? null], ['Reranker', item.reranker_score]]
            .filter(([, score]) => score !== null).map(([label, score]) => <small key={label}><abbr title={label === 'BM25' ? 'Keyword match score' : label === 'Dense' ?
              'Meaning-based similarity score' : label === 'RRF' ? 'Combined retrieval rank score' : 'Relevance score after reordering evidence'}>{label}</abbr> {score} </small>)}
          {trace.nli_results.filter(nli => nli.evidence_id === item.evidence_id).map((nli, index) =>
            <p key={index}><abbr title="Natural language inference estimates whether a passage supports or contradicts the claim">NLI</abbr> {nli.label} · {nli.model_name}@{nli.model_revision} · {Object.entries(nli.probabilities).map(([name, value]) => name + ' ' + value).join(' · ')}</p>)}
          {trace.numeric_checks.filter(check => check.evidence_id === item.evidence_id).map((check, index) =>
            <div key={index}><strong>{check.result}</strong>{check.tolerance !== null && <small> · tolerance {check.tolerance}</small>}
              {check.incomparable_reason && <p>{check.incomparable_reason}</p>}
              <ol>{check.trace.map((step, stepIndex) => <li key={stepIndex}>{step}</li>)}</ol></div>)}
        </article>)}
        {trace.nli_results.length === 0 && <p className="annotation">No NLI results available.</p>}
      </section>
      <section><h2>Review history</h2>{reviews.length === 0 && <p>No reviews yet.</p>}
        {reviews.map(review => <article className="evidence" key={review.review_id}>
          <strong>{review.reviewer_id}</strong> · <time>{date(review.created_at)}</time>
          <p>{review.note}</p><small>{review.previous_verdict} to {review.override_verdict}
          {review.flag_for_rerun && ' · Flagged for rerun'}</small></article>)}</section>
    </div><aside><section className="margin-note"><h2>Verdict</h2>{trace.verdict.policy_version.startsWith("synthetic-fixtures-") && <p>Synthetic test verdict</p>}<p>System <Status value={trace.verdict.verdict_status} /></p>
      {reviews[0] && <p>Human <Status value={reviews[0].override_verdict} /></p>}
      <p className="annotation">{trace.verdict.policy_version} · {date(trace.verdict.run_timestamp)}</p>
      {typeof trace.verdict.policy_rule_fired === "number" && <p>Rule {trace.verdict.policy_rule_fired}</p>}
      {(trace.verdict.reason || trace.verdict.abstention_reason) &&
        <p>{(trace.verdict.reason || trace.verdict.abstention_reason)?.replaceAll('_', ' ')}</p>}
    </section><ReviewForm id={trace.claim_id} runId={trace.verdict.run_id} onReview={onReview} /></aside></div>
  </>;
}

function Explorer({project, mode}: {project: string; mode: 'claims' | 'evidence'}) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('');
  const [page, setPage] = useState(1);
  const parameters = new URLSearchParams({q: query, page: String(page)});
  if (filter) parameters.set('status', filter);
  const result = useResource<{total: number; claims?: ProjectClaim[]; evidence?: Source[]}>(
    '/projects/' + project + '/' + mode + '?' + parameters,
  );
  return <><Heading title={mode === 'claims' ? 'Claim explorer' : 'Evidence explorer'}>
    <a className="button secondary-button" href={projectPath(project)}>Project overview</a>
  </Heading>
    <div className="workspace-filters">
      <label>Search {mode}<input type="search" maxLength={255} value={query}
        onChange={e => {setQuery(e.target.value); setPage(1);}} /></label>
      {mode === 'claims' && <label>Verdict<select value={filter}
        onChange={e => {setFilter(e.target.value); setPage(1);}}>
        <option value="">Any verdict</option>
        {verdicts.map(verdict => <option key={verdict}>{verdict}</option>)}
      </select></label>}
    </div>
    {!result.data ? <Loading error={result.error} /> : <>
      {result.data.total === 0 && <p>No {mode} match this view.</p>}
      {result.data.claims?.length ? <div className="table-wrap"><table><thead><tr>
        <th>Claim</th><th>Verdict</th><th><abbr title="Confidence from the verdict policy, when available">Confidence</abbr></th>
        <th>Source paper</th><th>Evidence</th>
      </tr></thead><tbody>{result.data.claims.map(claim => <tr key={claim.claim_id}>
        <td><a className="claim-link" href={projectPath(project) + '/claims/' + claim.claim_id}>{claim.claim_text}</a></td>
        <td><Status value={claim.verdict_status} /></td>
        <td>{claim.confidence == null ? '—' : Math.round(claim.confidence * 100) + '%'}</td>
        <td><SourceLink project={project} document={claim.document_id} anchor={claim.source_anchor}
          passage={claim.claim_text} title={claim.document_name}>
          {claim.document_name} · {anchorLabel(claim.source_anchor)}</SourceLink></td>
        <td>{claim.evidence_locations.length ? <ul className="evidence-locations">
          {claim.evidence_locations.map(source => <li key={source.evidence_id}>
            <EvidenceLocation source={source} project={project} /></li>)}</ul> : 'No evidence'}</td>
      </tr>)}</tbody></table></div> : null}
      {result.data.evidence?.map(source => <article className="evidence" key={source.evidence_id}>
        <EvidenceLocation source={source} project={project} /><p>{source.evidence_text}</p>
      </article>)}
      {result.data.total > 20 && <Pagination total={result.data.total} page={page} setPage={setPage} />}
    </>}
  </>;
}

function OriginalPaper({id, project}: {id: string; project: string}) {
  const document = useResource<Document>('/documents/' + id);
  return document.data ? <><Heading title={document.data.display_name}>
    <a href={projectPath(project) + '/documents/' + id}>Back to paper</a>
  </Heading><PdfViewer document={id} /></> : <Loading error={document.error} />;
}

function Runs({project}: {project: string}) {
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<string | null>(null);
  const result = useResource<{total: number; runs: Run[]}>('/projects/' + project + '/runs?page=' + page);
  const detail = useResource<Run>(selected ? '/runs/' + selected : null);
  return <><Heading title="Analysis runs" />
    {!result.data ? <Loading error={result.error} /> : <>
    {result.data.runs.length === 0 && <p>No runs yet.</p>}
    <div className="table-wrap"><table><thead><tr><th>Run</th><th>Status</th><th>Started</th><th>Finished</th><th>Claims</th><th>Report</th></tr></thead>
      <tbody>{result.data.runs.map(run => <tr key={run.run_id}>
        <td><button className="text-button" onClick={() => setSelected(run.run_id)}>{run.run_id.slice(0, 8)}</button></td>
        <td><Status value={run.status} /></td><td>{date(run.started_at)}</td><td>{date(run.completed_at)}</td>
        <td>{run.claim_count ?? 'â€”'}</td><td>{run.status === 'complete' ?
        <><a href={apiBase + '/runs/' + run.run_id + '/report?format=json'} target="_blank" rel="noreferrer">JSON</a> · <a href={apiBase + '/runs/' + run.run_id + '/report?format=html'} target="_blank" rel="noreferrer">HTML</a></> : 'â€”'}</td>
      </tr>)}</tbody></table></div><Pagination page={page} total={result.data.total} setPage={setPage} /></>}
      {selected && <section><h2>Run configuration</h2>{!detail.data ? <Loading error={detail.error} /> :
        <dl className="facts">{Object.entries({...detail.data.configuration, ...detail.data.input_hashes})
          .map(([key, value]) => <div key={key}><dt>{key.replaceAll('_', ' ')}</dt><dd>{value == null ? 'â€”' : typeof value === 'object' ? JSON.stringify(value) : String(value)}</dd></div>)}</dl>}</section>}
  </>;
}

function ProjectsIndex({projects, error}: {projects: Project[]; error?: string}) {
  const [target, setTarget] = useState<string | null>(null);
  const [edit, setEdit] = useState<'rename' | 'duplicate' | null>(null);
  const [editName, setEditName] = useState('');
  const [editError, setEditError] = useState('');
  const [saving, setSaving] = useState(false);
  function openEdit(project: Project, action: 'rename' | 'duplicate') {
    setTarget(project.project_id);
    setEditError('');
    setEditName(action === 'duplicate' ? project.name.slice(0, 248) + ' (copy)' : project.name);
    setEdit(action);
  }
  async function saveProject(event: FormEvent) {
    event.preventDefault();
    if (!editName.trim()) return;
    setSaving(true);
    setEditError('');
    const path = '/projects/' + target;
    try {
      const saved = await request<Project>(
        edit === 'duplicate' ? path + '/duplicate' : path,
        edit === 'duplicate' ? post({name: editName.trim()}) :
          {...post({name: editName.trim()}), method: 'PATCH'},
      );
      if (edit === 'duplicate') window.location.hash = projectPath(saved.project_id);
      window.location.reload();
    } catch (failure) { setEditError(message(failure)); setSaving(false); }
  }
  return <><Heading title="Projects"><a className="button" href="#/">Add new</a></Heading>
    {error ? <p className="error" role="alert">{error}</p> : projects.length === 0 ?
      <p>No projects yet. Add a paper to create one.</p> :
      <ul className="ledger projects-ledger">{projects.map(project => <li key={project.project_id}>
        <div className="project-list-row">
          <a href={projectPath(project.project_id)}>{project.name}</a>
          <small>{project.document_count} {project.document_count === 1 ? 'document' : 'documents'}</small>
          {engineeringEnabled && <div className="project-actions project-row-actions">
            <button className="secondary-button" aria-label={'Rename ' + project.name} disabled={saving}
              onClick={() => openEdit(project, 'rename')}>Rename</button>
            <button className="secondary-button" aria-label={'Duplicate ' + project.name} disabled={saving}
              onClick={() => openEdit(project, 'duplicate')}>Duplicate</button>
          </div>}
        </div>
    {edit && target === project.project_id && <form className="field-sheet project-edit" onSubmit={saveProject}>
      <h2>{edit === 'rename' ? 'Rename project' : 'Duplicate project'}</h2>
      {edit === 'duplicate' && <p>Create an empty project with the same description.</p>}
      <label>Project name<input autoFocus required maxLength={255} value={editName} onChange={e => setEditName(e.target.value)} /></label>
      {editError && <p role="alert" className="error">{editError}</p>}
      <div className="project-actions"><button type="button" className="secondary-button" disabled={saving}
        onClick={() => setEdit(null)}>Cancel</button>
        <button disabled={saving || !editName.trim()}>{saving ? 'Saving…' : edit === 'rename' ? 'Save name' : 'Create copy'}</button>
      </div>
    </form>}
      </li>)}</ul>}
  </>;
}

export function App() {
  const [segments, setSegments] = useState(route);
  const [collapsed, setCollapsed] = useState(false);
  const appHistory = useRef([window.location.hash]);
  useEffect(() => {
    const update = () => {
      const history = appHistory.current;
      const hash = window.location.hash;
      if (history[history.length - 2] === hash) history.pop();
      else if (history[history.length - 1] !== hash) history.push(hash);
      setSegments(route());
      window.scrollTo(0, 0);
    };
    window.addEventListener('hashchange', update);
    return () => window.removeEventListener('hashchange', update);
  }, []);
  const [section, projectId, view, id] = segments;
  const engineering = engineeringEnabled && section === 'engineering';
  const projects = useResource<{projects: Project[]}>('/projects');
  const project = useResource<Project>(section === 'projects' && projectId ? '/projects/' + projectId : null);
  let screen: ReactNode = <Upload key={segments.join('/')} />;
  if (engineering) screen = <EngineeringRuns />;
  else if (section === 'projects' && !projectId) screen = <ProjectsIndex projects={projects.data?.projects ?? []} error={projects.error} />;
  else if (section === 'projects' && projectId) {
    if (!project.data) screen = <Loading error={project.error} />;
    else if (view === 'upload') screen = <Upload key={projectId} project={project.data} />;
    else if (engineeringEnabled && view === 'explore-claims') screen = <Explorer key={projectId + view} project={projectId} mode="claims" />;
    else if (engineeringEnabled && view === 'evidence') screen = <Explorer key={projectId + view} project={projectId} mode="evidence" />;
    else if (engineeringEnabled && view === 'pdf' && id) screen = <OriginalPaper key={window.location.hash} id={id} project={projectId} />;
    else if (view === 'runs') screen = <Runs key={projectId} project={projectId} />;
    else if (view === 'claims' && id) screen = <Detail key={id} id={id} project={projectId} />;
    else if (view === 'documents' && id) screen = <Claims key={id} id={id} project={projectId} />;
    else screen = <Documents key={projectId} project={project.data} />;
  }
  return <SourceDrawerProvider><div className={collapsed ? "shell shell-collapsed" : "shell"}><a className="skip-link" href="#main-content" onClick={event => { event.preventDefault(); document.getElementById("main-content")?.focus(); }}>Skip to workspace</a><aside className="rail">
    <div className="rail-header">
      <a className="brand" href="#/" title="EvidenceGraph" aria-label="EvidenceGraph home">
        <img className="graph-mark" src={import.meta.env.BASE_URL + "evidencegraph-logo.png"} alt="" />
        <span className="brand-name">Evidence<em>Graph</em></span>
      </a>
      <button type="button" className="rail-toggle" aria-controls="rail-navigation"
        aria-expanded={!collapsed} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        onClick={() => setCollapsed(value => !value)}>
        <span aria-hidden="true">{collapsed ? "\u203a" : "\u2039"}</span>
      </button>
    </div>
    <div className="rail-body" id="rail-navigation">
      <div className="rail-actions">
        <a className="rail-action" href="#/" aria-label="Add new" title="Add new">
          <span className="paper-icon" aria-hidden="true" /><span className="rail-label">Add new</span>
        </a>
        {engineeringEnabled && <a className="rail-action" href="#/engineering" aria-label="Inspect a run"
          title="Inspect a run" aria-current={engineering ? 'page' : undefined}>
          <span className="search-icon" aria-hidden="true" /><span className="rail-label">Inspect a run</span>
        </a>}
      </div>
      <nav aria-label="Projects">
        <h2><a className="rail-action" href="#/projects" aria-label="Projects" title="Projects"
          aria-current={section === 'projects' && !projectId ? 'page' : undefined}>
          <span className="folder-icon" aria-hidden="true" /><span className="rail-label">Projects</span>
        </a></h2>
        {!collapsed && projects.data?.projects.map(item =>
          <div className="rail-project" key={item.project_id}>
            <a href={projectPath(item.project_id)} aria-current={item.project_id === projectId ? 'page' : undefined}>{item.name}</a>
          </div>)}
        {!collapsed && projects.error && <small>Project list unavailable.</small>}
        {!collapsed && projects.data?.projects.length === 0 && <small>No projects yet.</small>}
      </nav>
    </div>
  </aside><main id="main-content" tabIndex={-1}>{!engineeringEnabled && <p role="status">Demo mode · Results are illustrative</p>}{section === 'projects' && projectId && view && <button type="button" className="button secondary-button subpage-back"
      onClick={() => {
        if (appHistory.current.length > 1) window.history.back();
        else window.location.hash = projectPath(projectId);
      }}>Back</button>}{screen}</main></div></SourceDrawerProvider>;
}






import { createContext, useContext, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { anchorLabel, apiBase, engineeringEnabled } from './api';
import type { Anchor, Claim, Document, Project } from './api';

export type OverviewData = {project: Project; claims: number; supported: number; needs_review: number; contradicted: number; runs: number};
export type Source = {evidence_id: string; evidence_text: string; source_anchor: Anchor; document_id: string; document_name: string};
export type ProjectClaim = Claim & {document_id: string; document_name: string; evidence_locations: Source[]};
export const pdfUrl = (document: string) => apiBase + '/documents/' + document + '/pdf';
const projectUrl = (project: string) => '#/projects/' + project;

export function errorExplanation(code: string) {
  const explanations: Record<string, string> = {
    scanned_pdf_unsupported: 'This PDF has no usable text. Run text recognition or upload a text-based copy.',
    embedding_generation_failed: 'The search model could not process the paper. Retry after the worker is ready.',
    claim_extraction_failed: 'The worker could not extract claims. Retry or check that the PDF has selectable text.',
    numeric_verification_failed: 'A numeric check failed. Retry the analysis and check the worker logs if it repeats.',
    semantic_verification_failed: 'A verification model could not finish. Retry after the worker is ready.',
    parse_failed: 'The file could not be read. Check that the PDF opens and that the companion CSV is valid.',
    attempts_exhausted: 'Automatic retries ran out. Use Retry analysis to start a fresh attempt.',
    persistence_failed: 'The worker could not save the result. Check the database connection and retry.',
  };
  return explanations[code] ?? 'Processing failed. Retry the analysis and check worker logs if it repeats. (' + code + ')';
}

export function Overview({data, project}: {data: OverviewData; project: string}) {
  return <section className="project-overview" aria-label="Project overview">
    {data.project.description && <p>{data.project.description}</p>}
    <dl className="overview-metrics">
      {([['Papers', data.project.document_count], ['Claims', data.claims], ['Supported', data.supported],
        ['Needs review', data.needs_review], ['Contradicted', data.contradicted]] as const).map(([label, count]) =>
        <div key={label}><dt>{label}</dt><dd>{count}</dd></div>)}
    </dl>
    <nav className="workspace-links" aria-label="Project workspace">
      <a href={projectUrl(project)}>Documents <span>{data.project.document_count}</span></a>
      <a href={projectUrl(project) + '/explore-claims'}>Claim explorer <span>{data.claims}</span></a>
      <a href={projectUrl(project) + '/runs'}>Analysis runs <span>{data.runs}</span></a>
      <a href={projectUrl(project) + '/evidence'}>Evidence explorer <span aria-hidden="true">↗</span></a>
    </nav>
  </section>;
}

export function DocumentTable({documents, project}: {documents: Document[]; project: string}) {
  const [selected, setSelected] = useState<string[]>([]);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState('');
  const visibleSelected = documents.filter(doc => selected.includes(doc.document_id)).map(doc => doc.document_id);
  const allVisibleSelected = documents.length > 0 && visibleSelected.length === documents.length;
  const documentUrl = (doc: Document) => projectUrl(project) + '/documents/' + doc.document_id;
  async function bulkDownload() {
    setDownloading(true);
    setDownloadError('');
    try {
      const response = await fetch(apiBase + '/projects/' + project + '/downloads', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({document_ids: visibleSelected}),
      });
      if (!response.ok) throw new Error((await response.json().catch(() => null))?.message ?? 'Download failed. Try again.');
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = 'project-papers.zip';
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (error) { setDownloadError(error instanceof Error ? error.message : 'Download failed.'); }
    finally { setDownloading(false); }
  }
  return <section aria-labelledby="project-documents">
    <h2 id="project-documents">Documents</h2>
    {documents.length === 0 ? <p>This project has no papers yet.</p> : <>
      {engineeringEnabled && visibleSelected.length > 0 && <button className="secondary-button download-selected"
        disabled={downloading || visibleSelected.length > 100} onClick={bulkDownload}>
        {downloading ? 'Preparing ZIP…' : 'Download selected (' + visibleSelected.length + ')'}
      </button>}
      {visibleSelected.length > 100 && <p>Select 100 papers or fewer for a ZIP download.</p>}
      {downloadError && <p role="alert" className="error">{downloadError}</p>}
      <div className="table-wrap"><table><thead><tr>
          {engineeringEnabled && <th><input type="checkbox" aria-label="Select all visible papers" checked={allVisibleSelected}
            onChange={() => setSelected(previous => allVisibleSelected ?
              previous.filter(id => !visibleSelected.includes(id)) :
              [...new Set([...previous, ...documents.map(doc => doc.document_id)])])} /></th>}
          <th>Document</th><th>Uploaded</th><th>Status</th><th>Claims</th>
          {engineeringEnabled && <th>Original</th>}
        </tr></thead><tbody>{documents.map(doc => <tr key={doc.document_id}>
          {engineeringEnabled && <td><input type="checkbox" aria-label={'Select ' + doc.display_name} checked={selected.includes(doc.document_id)}
            onChange={() => setSelected(previous => previous.includes(doc.document_id) ?
              previous.filter(id => id !== doc.document_id) : [...previous, doc.document_id])} /></td>}
          <td><a href={documentUrl(doc)}>{doc.display_name}</a>
            {doc.error_message && <small className="error">{errorExplanation(doc.error_message)}</small>}</td>
          <td>{doc.created_at ? new Date(doc.created_at).toLocaleString() : '—'}</td>
          <td><span className="status" data-status={doc.status}>{doc.status}</span></td>
          <td>{doc.claim_count ?? '—'}</td>
          {engineeringEnabled && <td><a href={pdfUrl(doc.document_id) + '?download=true'}>PDF</a></td>}
        </tr>)}</tbody></table></div>
    </>}
  </section>;
}

function sourceLink(project: string, document: string, anchor: Anchor, passage: string) {
  const query = new URLSearchParams({page: String(anchor.page ?? 1), passage: passage.slice(0, 1600)});
  if (anchor.anchor_id) query.set('anchor', anchor.anchor_id);
  return projectUrl(project) + '/pdf/' + document + '?' + query;
}

type SourcePreview = {document: string; anchor: Anchor; passage: string; title: string};
const SourceDrawerContext = createContext<((source: SourcePreview) => void) | null>(null);

export function SourceDrawerProvider({children}: {children: ReactNode}) {
  const [source, setSource] = useState<SourcePreview>();
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (source && dialog.current && !dialog.current.open) dialog.current.showModal();
  }, [source]);

  return <SourceDrawerContext.Provider value={setSource}>
    {children}
    <dialog ref={dialog} className="source-drawer" aria-labelledby="source-drawer-title"
      onClick={event => { if (event.target === event.currentTarget) dialog.current?.close(); }}>
      <div className="source-drawer-inner">
        <header className="source-drawer-header">
          <h2 id="source-drawer-title">{source?.title ?? 'Source preview'}</h2>
          <button type="button" className="secondary-button" onClick={() => dialog.current?.close()}>Close</button>
        </header>
        {source && (source.anchor.page != null ?
          <PdfViewer key={JSON.stringify(source)} document={source.document}
            source={{page: source.anchor.page, anchor: source.anchor.anchor_id, passage: source.passage}} /> :
          <section><p className="annotation">{anchorLabel(source.anchor)}</p>
            <blockquote>{source.passage}</blockquote></section>)}
      </div>
    </dialog>
  </SourceDrawerContext.Provider>;
}

export function SourceLink({project, document, anchor, passage, title = 'Source preview', children}: {
  project: string; document: string; anchor: Anchor; passage: string; title?: string; children: ReactNode;
}) {
  const open = useContext(SourceDrawerContext);
  if (anchor.page == null) {
    return open ? <button type="button" className="text-button"
      onClick={() => open({document, anchor, passage, title})}>{children}</button> : <span>{children}</span>;
  }
  return <a href={sourceLink(project, document, anchor, passage)} onClick={event => {
    if (!open || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    open({document, anchor, passage, title});
  }}>{children}</a>;
}

export function EvidenceLocation({source, project}: {source: Source; project: string}) {
  const anchor = source.source_anchor;
  return <SourceLink project={project} document={source.document_id} anchor={anchor}
    passage={source.evidence_text} title={source.document_name}>
    {source.document_name} · {anchorLabel(anchor)}
  </SourceLink>;
}

export function PdfViewer({document, source}: {
  document: string; source?: {page: number; passage: string; anchor?: string};
}) {
  const params = new URLSearchParams(window.location.hash.split('?')[1]);
  const initial = source?.page ?? Math.max(1, Math.floor(Number(params.get('page')) || 1));
  const passage = source ? source.passage : params.get('passage') ?? '';
  const anchor = source ? source.anchor : params.get('anchor');
  const [page, setPage] = useState(initial);
  const [image, setImage] = useState('');
  const [error, setError] = useState('');
  const [highlight, setHighlight] = useState(false);
  const [pageCount, setPageCount] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let imageUrl = '';
    const query = new URLSearchParams();
    if (page === initial) {
      if (anchor) query.set('anchor', anchor);
      if (passage) query.set('passage', passage.slice(0, 1600));
    }
    setImage('');
    setError('');
    setHighlight(false);
    fetch(pdfUrl(document) + '/pages/' + page + '?' + query, {signal: controller.signal})
      .then(async response => {
        if (!response.ok) throw new Error((await response.json().catch(() => null))?.message ?? 'Could not open this page.');
        const imageData = await response.blob();
        if (controller.signal.aborted) return;
        imageUrl = URL.createObjectURL(imageData);
        setPageCount(Number(response.headers.get('X-PDF-Page-Count')) || 0);
        setImage(imageUrl);
        setHighlight(response.headers.get('X-Evidence-Highlight') === 'found');
      })
      .catch(failure => { if (!controller.signal.aborted) setError(failure.message); });
    return () => { controller.abort(); if (imageUrl) URL.revokeObjectURL(imageUrl); };
  }, [document, page, initial, anchor, passage]);
  return <section className="pdf-viewer">
    <div className="project-actions">
      <button disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
      <span>Page {page}{pageCount > 0 && ' of ' + pageCount}</span>
      <button disabled={!image || (pageCount > 0 && page >= pageCount)} onClick={() => setPage(page + 1)}>Next</button>
      {page !== initial && <button className="secondary-button" onClick={() => setPage(initial)}>Back to source page</button>}
      <a className="button secondary-button" href={pdfUrl(document) + '?download=true'}>Download original PDF</a>
    </div>
    {page === initial && passage && <details open><summary>Source passage</summary><blockquote>{passage}</blockquote>
      {image && !highlight && <p>The viewer opened the source page. A highlight could not be located for this passage.</p>}</details>}
    {error ? <p className="error" role="alert">{error}</p> :
      image ? <img src={image} alt={'Original PDF page ' + page + (highlight ? ' with evidence highlighted' : '')} /> :
      <p role="status">Loading page…</p>}
  </section>;
}

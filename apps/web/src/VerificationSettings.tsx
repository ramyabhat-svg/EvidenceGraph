import { useEffect, useState } from 'react';
import { post, request } from './api';
import type { Document } from './api';

const fields = [
  ['policy_tau_ext', 'Claim extraction', 'Minimum confidence in the extracted claim.'],
  ['policy_tau_ret', 'Evidence relevance', 'Minimum score for evidence to count as relevant.'],
  ['policy_tau_e', 'Text support', 'Minimum score for the text to support a claim.'],
  ['policy_tau_c', 'Text contradiction', 'Minimum score for the text to contradict a claim.'],
] as const;
type Thresholds = Record<typeof fields[number][0], number>;

const presets: Record<string, Thresholds> = {
  Balanced: {policy_tau_ext: .65, policy_tau_ret: .50, policy_tau_e: .75, policy_tau_c: .75},
  Strict: {policy_tau_ext: .80, policy_tau_ret: .65, policy_tau_e: .85, policy_tau_c: .85},
  Flexible: {policy_tau_ext: .50, policy_tau_ret: .35, policy_tau_e: .65, policy_tau_c: .65},
};

export function VerificationSettings({project, documents, close}: {
  project: string; documents: Document[]; close: () => void;
}) {
  const path = '/projects/' + project + '/verification-settings';
  const [preset, setPreset] = useState('Balanced');
  const [values, setValues] = useState(presets.Balanced);
  const [paper, setPaper] = useState('');
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const eligible = documents.filter(doc => doc.status === 'complete' || doc.status === 'error');
  const selectedPaper = eligible.find(doc => doc.document_id === paper)?.document_id ?? '';

  useEffect(() => {
    let current = true;
    request<{thresholds: Thresholds | null}>(path).then(({thresholds}) => {
      if (!current) return;
      if (thresholds) {
        setValues(thresholds);
        setPreset(Object.keys(presets).find(name =>
          fields.every(([key]) => presets[name][key] === thresholds[key])) ?? 'Balanced');
      }
      setReady(true);
    }).catch((failure: Error) => { if (current) setError(failure.message); });
    return () => { current = false; };
  }, [path]);

  async function save(runPaper: boolean) {
    setError('');
    setNotice('');
    setBusy(true);
    try {
      if (runPaper) {
        await request('/documents/' + selectedPaper + '/analyze', post({verification_settings: values}));
        window.location.hash = '/projects/' + project + '/documents/' + selectedPaper;
      } else {
        await request(path, {...post(values), method: 'PUT'});
        setNotice('Saved for future runs in this project.');
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not save verification settings.');
    } finally {
      setBusy(false);
    }
  }

  return <section className="field-sheet verification-settings" aria-labelledby="verification-settings-title">
    <h2 id="verification-settings-title">Verification settings</h2>
    <p>Presets are starting points. Check the evidence on a sample paper before relying on its verdicts.</p>
    {!ready && !error && <p role="status">Loading settings...</p>}
    <form onSubmit={event => {
      event.preventDefault();
      void save((event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'run');
    }}>
      <fieldset disabled={busy || !ready}>
        <label>Preset<select value={preset} onChange={event => {
          setPreset(event.target.value);
          setValues(presets[event.target.value]);
        }}>
          {Object.keys(presets).map(name => <option key={name}>{name}</option>)}
        </select></label>
        <details>
          <summary>Advanced thresholds</summary>
          {fields.map(([key, label, help]) => <label key={key}>{label}
            <input type="number" min="0" max="1" step="any" required
              value={Number.isNaN(values[key]) ? '' : values[key]}
              onChange={event => setValues({...values, [key]: event.target.valueAsNumber})} />
            <small>{help}</small>
          </label>)}
          <button type="button" className="secondary-button" onClick={() => setValues(presets[preset])}>
            Reset to preset
          </button>
        </details>
        <label>Paper to run again<select value={selectedPaper} onChange={event => setPaper(event.target.value)}>
          <option value="">Choose a paper (optional)</option>
          {eligible.map(doc => <option key={doc.document_id} value={doc.document_id}>{doc.display_name}</option>)}
        </select></label>
        <div className="project-actions">
          <button type="submit" className="secondary-button">Save settings</button>
          <button type="submit" value="run" disabled={!selectedPaper}>Save and run again</button>
        </div>
      </fieldset>
    </form>
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert" className="error">{error}</p>}
    <button type="button" className="secondary-button" disabled={busy} onClick={close}>Close settings</button>
  </section>;
}

import React, { useState } from 'react';
import { CheckCircle2, ShieldAlert } from 'lucide-react';
import { getReconciliation, type ReconciliationReport } from './adminClient';
import { ErrorMessage, errorText, formatDateTime, outlineButton } from './adminUi';

/** Runs the read-only books check: ledger balances and our payout status vs Paystack's own record. */
export const ReconciliationCard: React.FC = () => {
  const [report, setReport] = useState<ReconciliationReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      setReport(await getReconciliation(true));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-labelledby="recon-title" className="mt-8 rounded-3xl border border-[#E4E4E4] bg-white p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="recon-title" className="text-lg text-slate-900">Reconciliation</h2>
          <p className="text-xs text-slate-500">Checks every ledger entry balances and compares recent payouts with Paystack's own records. Read-only.</p>
        </div>
        <button type="button" onClick={run} disabled={busy} className={outlineButton}>{busy ? 'Checking…' : report ? 'Run again' : 'Run check'}</button>
      </div>
      {error && <div className="mt-3"><ErrorMessage message={error} /></div>}
      {report && (
        <div className="mt-4" role="status">
          <p className={`flex items-center gap-2 text-sm font-medium ${report.ok ? 'text-emerald-700' : 'text-red-700'}`}>
            {report.ok ? <CheckCircle2 className="h-4 w-4" /> : <ShieldAlert className="h-4 w-4" />}
            {report.ok ? 'Books reconcile' : 'Mismatches found'}
            <span className="font-normal text-slate-500">
              · {report.journalEntriesChecked} ledger entries, {report.payoutsChecked} payouts, {report.providerChecked} checked with Paystack · {formatDateTime(report.checkedAt)}
            </span>
          </p>
          {!report.providerAvailable && <p className="mt-2 text-xs text-amber-700">Paystack could not be reached (or its test-mode quota is used up), so payouts were not compared with it.</p>}
          {report.findings.length > 0 && (
            <ul className="mt-3 space-y-2 text-sm">
              {report.findings.map((f, i) => (
                <li key={i} className={`rounded-xl border p-3 ${f.severity === 'error' ? 'border-red-200 bg-red-50 text-red-800' : 'border-amber-200 bg-amber-50 text-amber-800'}`}>
                  <span className="font-medium">{f.kind.replace(/_/g, ' ')}</span>: {f.message}{f.reference ? ` (${f.reference})` : ''}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
};

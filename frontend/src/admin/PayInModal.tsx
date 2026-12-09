import React, { useEffect, useRef, useState } from 'react';
import { formatKobo, nairaToKobo } from '../lib/money';
import { ModalShell } from '../components/modals/ModalShell';
import { createAdminPayIn, previewAdminPayIn, type AdminPayIn, type AdminPayInPreview } from './adminClient';
import { RunBreakdown } from './RunBreakdown';
import { ErrorMessage, Loading, Pill, Table, errorText, inputClass } from './adminUi';

const PRESETS = [250_000, 500_000, 850_000, 1_200_000];

/** FR-32: review the user's account and rules, enter an amount, initiate, then see the confirmed split. */
export const PayInModal: React.FC<{ userId: string | null; onClose: () => void; onDone?: () => void }> = ({ userId, onClose, onDone }) => {
  const [preview, setPreview] = useState<AdminPayInPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [amount, setAmount] = useState('');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<AdminPayIn | null>(null);
  const key = useRef('');

  useEffect(() => {
    if (!userId) return;
    key.current = crypto.randomUUID(); // one key per opened modal: a double-click or retry can never pay twice
    setPreview(null);
    setError(null);
    setResult(null);
    setAmount('');
    previewAdminPayIn(userId).then(setPreview).catch((e) => setError(errorText(e)));
  }, [userId]);

  const kobo = (() => {
    try {
      return amount ? nairaToKobo(amount) : 0;
    } catch {
      return 0;
    }
  })();

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!userId || kobo <= 0) return;
    setBusy(true);
    setError(null);
    try {
      setResult(await createAdminPayIn(userId, kobo, key.current));
      onDone?.();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell open={userId !== null} onClose={onClose} title="Initiate salary pay-in" subtitle="Sandbox test: credits the user's salary account and runs their split" maxWidthClass="max-w-3xl">
      {!preview && !error && <Loading />}
      {error && <ErrorMessage message={error} />}
      {preview && !result && (
        <form onSubmit={submit} className="space-y-4">
          <div className="rounded-2xl border border-[#E4E4E4] p-4 text-sm">
            <p className="font-medium text-slate-900">{preview.userName}</p>
            <p className="text-slate-600">{preview.bankName} · {preview.accountNumber ?? 'No account number'} · {preview.accountName}</p>
            <p className="mt-1 text-slate-600">Current salary balance: <strong>{formatKobo(preview.salaryBalanceKobo)}</strong></p>
          </div>
          <div>
            <p className="mb-2 text-sm font-medium text-slate-900">Active rules that will run, in order</p>
            {preview.rules.length === 0 ? (
              <p className="rounded-xl bg-amber-50 p-3 text-sm text-amber-700">This user has no active rules: the money will be credited and nothing will be split.</p>
            ) : (
              <div className="overflow-x-auto rounded-xl border border-[#E4E4E4]">
                <Table head={['#', 'Rule', 'Destination', 'Method', 'Value']} className="min-w-[520px]">
                  {preview.rules.map((r) => (
                    <tr key={r.id}>
                      <td className="px-4 py-2.5">{r.priority}</td>
                      <td className="px-4 py-2.5">{r.name}</td>
                      <td className="px-4 py-2.5">{r.destinationLabel}</td>
                      <td className="px-4 py-2.5">{r.ruleType === 'FIXED_KOBO' ? 'Fixed' : 'Percentage'}</td>
                      <td className="px-4 py-2.5">{r.ruleType === 'FIXED_KOBO' ? formatKobo(r.value) : `${r.value}%`}</td>
                    </tr>
                  ))}
                </Table>
              </div>
            )}
          </div>
          <div>
            <label htmlFor="payin-amount" className="mb-2 block text-sm text-slate-900">Salary amount (₦)</label>
            <input id="payin-amount" inputMode="decimal" required value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="850000" className={inputClass} />
            <div className="mt-2 flex flex-wrap gap-2">
              {PRESETS.map((p) => (
                <button key={p} type="button" onClick={() => setAmount(String(p))} className="rounded-full border border-[#E4E4E4] px-3 py-1 text-xs text-slate-700 hover:border-[#24A0ED]">
                  ₦{p.toLocaleString('en-NG')}
                </button>
              ))}
            </div>
          </div>
          <button type="submit" disabled={busy || !preview.eligible || kobo <= 0} className="w-full rounded-2xl bg-[#2AA3F0] py-3 text-sm font-medium text-white hover:bg-[#1B8CD4] disabled:opacity-50">
            {busy ? 'Waiting for confirmation…' : `Pay ${kobo > 0 ? formatKobo(kobo) : ''} into ${preview.userName}'s salary account`}
          </button>
          {!preview.eligible && <p className="text-xs text-red-600">Not eligible: {preview.ineligibleReason}</p>}
        </form>
      )}
      {result && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <Pill value={result.status === 'CONFIRMED' ? 'Completed' : 'Pending'} />
            <span>Submitted <strong>{formatKobo(result.amountKobo)}</strong>{result.status === 'CONFIRMED' ? ', confirmed and credited.' : ' (already recorded earlier: nothing was credited twice).'}</span>
            <span className="rounded-full bg-slate-100 px-2.5 py-1 text-[11px] text-slate-600">{result.environment} test activity</span>
          </div>
          <p className="text-xs text-slate-500">Reference {result.reference}</p>
          {result.execution ? <RunBreakdown execution={result.execution} /> : <p className="rounded-xl bg-slate-50 p-3 text-sm text-slate-600">{result.splitResult ?? 'No split ran.'}</p>}
          <button type="button" onClick={onClose} className="rounded-2xl border border-[#24A0ED] px-5 py-2.5 text-sm font-medium text-[#24A0ED] hover:bg-[#F4F9FF]">Close</button>
        </div>
      )}
    </ModalShell>
  );
};

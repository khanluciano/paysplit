import React, { useState } from 'react';
import { Check, Copy, Sparkles } from 'lucide-react';
import { getStoredAccessToken, provisionDvaApi } from '../../api/client';
import { useAppState } from '../../context/AppStateContext';
import { formatKobo, nairaToKobo } from '../../lib/money';
import { ModalShell } from './ModalShell';

interface AccountDetailsModalProps {
  open: boolean;
  onClose: () => void;
  onSuccessMessage?: (msg: string) => void;
}

export const AccountDetailsModal: React.FC<AccountDetailsModalProps> = ({
  open,
  onClose,
  onSuccessMessage,
}) => {
  const { state, simulateSalaryPayIn, refreshFromServer } = useAppState();
  const real = Boolean(getStoredAccessToken());
  const dvaReady = !real || state.user.dvaStatus === 'ACTIVE';
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [creating, setCreating] = useState(false);
  const [copied, setCopied] = useState(false);
  const [amountInput, setAmountInput] = useState('850000');
  const [employerInput, setEmployerInput] = useState(state.user.employerName || 'Talent Nation');
  const [autoSplit, setAutoSplit] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(state.user.dvaAccountNumber);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Ignore clipboard failures in restricted environments
    }
  };

  const handleCreateAccount = async () => {
    setError(null);
    setCreating(true);
    try {
      await provisionDvaApi();
      await refreshFromServer();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not create your salary account');
    } finally {
      setCreating(false);
    }
  };

  const handleSimulate = async (e: React.FormEvent) => {
    e.preventDefault();
    const kobo = nairaToKobo(amountInput);
    if (kobo <= 0 || busy) return;
    setError(null);
    setBusy(true);
    try {
      const res = await simulateSalaryPayIn({
        amountKobo: kobo,
        employerName: employerInput,
        autoSplit,
      });
      const splitNote = res.splitPlan
        ? ` & auto-split ${formatKobo(res.splitPlan.totalAllocatedKobo)}`
        : '';
      onSuccessMessage?.(
        real
          ? `Sandbox salary of ${formatKobo(kobo)} credited.`
          : `Credited ${formatKobo(kobo)} from ${employerInput || 'Employer'}${splitNote}.`
      );
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not credit the salary account');
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title="Salary Account & Simulate Pay-In"
      subtitle="Dedicated Paystack Virtual Account (DVA) & sandbox salary trigger"
    >
      {/* Virtual Account Summary */}
      {dvaReady ? (
        <div className="rounded-2xl border border-[#E4E4E4] bg-[#F8FBFF] p-4">
          <div className="flex items-start justify-between gap-4">
            <div>
              <p className="text-[11px] font-medium uppercase tracking-wider text-slate-500">Account Number</p>
              <p className="mt-1 text-2xl font-bold tracking-tight text-slate-900">
                {state.user.dvaAccountNumber}
              </p>
              <p className="mt-2 text-xs text-slate-600">
                <span className="font-medium text-slate-900">{state.user.dvaAccountName}</span> •{' '}
                {state.user.dvaBankName}
              </p>
            </div>
            <button
              type="button"
              onClick={handleCopy}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E4E4E4] bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              {copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
              {copied ? 'Copied' : 'Copy'}
            </button>
          </div>
          {real && (
            <p className="mt-3 text-xs text-slate-500">
              Salary paid into this account is credited automatically. This page checks for new payments every few seconds.
            </p>
          )}
        </div>
      ) : (
        <div className="rounded-2xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
          <p className="font-semibold">Your salary account isn&apos;t set up yet</p>
          <p className="mt-1 text-xs">
            {state.user.dvaStatus === 'FAILED'
              ? 'The last attempt did not complete. You can try again.'
              : 'Create your dedicated account number so your employer can pay your salary into PaySplit. Identity verification and a phone number are required.'}
          </p>
          <button
            type="button"
            onClick={handleCreateAccount}
            disabled={creating}
            className="mt-3 rounded-xl bg-[#24A0ED] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1B8CD4] disabled:opacity-60"
          >
            {creating ? 'Creating…' : 'Create my salary account'}
          </button>
        </div>
      )}

      {/* Simulate Salary Pay-In Form */}
      <form onSubmit={handleSimulate} className="mt-5 space-y-4">
        <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-[#24A0ED]">
          <Sparkles className="h-3.5 w-3.5" />
          {real ? 'Add test salary (sandbox only)' : 'Simulate Salary Pay-In (Sandbox Webhook)'}
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {!real && (
          <div>
            <label htmlFor="f-accountdetailsmodal-employer-sender-1" className="mb-1.5 block text-xs font-medium text-slate-700">Employer / Sender *</label>
            <input id="f-accountdetailsmodal-employer-sender-1"
              type="text"
              required
              value={employerInput}
              onChange={(e) => setEmployerInput(e.target.value)}
              placeholder="e.g. Talent Nation"
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            />
          </div>
          )}
          <div>
            <label htmlFor="f-accountdetailsmodal-salary-amount-2" className="mb-1.5 block text-xs font-medium text-slate-700">Salary Amount (₦) *</label>
            <input id="f-accountdetailsmodal-salary-amount-2"
              type="text"
              required
              value={amountInput}
              onChange={(e) => setAmountInput(e.target.value)}
              placeholder="850000"
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            />
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          {[250000, 500000, 850000, 1200000].map((preset) => (
            <button
              key={preset}
              type="button"
              onClick={() => setAmountInput(String(preset))}
              className="rounded-lg border border-[#E4E4E4] bg-white px-2.5 py-1 text-xs font-medium text-slate-600 hover:border-[#24A0ED] hover:text-[#24A0ED]"
            >
              ₦{preset.toLocaleString('en-NG')}
            </button>
          ))}
        </div>

        {real ? (
          <p className="rounded-xl border border-slate-200 bg-slate-50/70 p-3 text-xs text-slate-600">
            This credits your real salary balance with test money so you can try the app. It is labelled as a sandbox
            simulation. Automatic splitting arrives with the split engine.
          </p>
        ) : (
        <label className="flex items-start gap-2.5 rounded-xl border border-slate-200 bg-slate-50/70 p-3 text-xs text-slate-700 cursor-pointer">
          <input
            type="checkbox"
            checked={autoSplit}
            onChange={(e) => setAutoSplit(e.target.checked)}
            disabled={state.user.kycStatus !== 'VERIFIED' || state.rules.length === 0}
            className="mt-0.5 rounded border-slate-300 text-[#24A0ED] focus:ring-[#24A0ED]"
          />
          <span>
            <strong className="font-medium text-slate-900">Auto-execute active split rules immediately</strong>
            <span className="block text-slate-500">
              {state.user.kycStatus !== 'VERIFIED'
                ? 'Requires KYC verification first (unverified funds stay in Salary Account).'
                : 'Simulates an instant charge.success webhook triggering your priority split rules.'}
            </span>
          </span>
        </label>
        )}

        {error && (
          <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            {error}
          </div>
        )}

        <div className="flex items-center gap-3 pt-1">
          <button
            type="button"
            onClick={onClose}
            className="flex-1 rounded-xl border border-[#E4E4E4] bg-white py-2.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={busy}
            className="flex-1 rounded-xl bg-[#24A0ED] py-2.5 text-sm font-semibold text-white hover:bg-[#1B8CD4] disabled:opacity-60"
          >
            {busy ? 'Crediting…' : real ? 'Add test salary' : 'Credit Salary Account'}
          </button>
        </div>
      </form>
    </ModalShell>
  );
};

import React, { useEffect, useRef, useState } from 'react';
import { Users, Wallet } from 'lucide-react';
import { useAppState } from '../../context/AppStateContext';
import { formatKobo, koboToNairaString, nairaToKobo } from '../../lib/money';
import { DestinationType, RuleType, SplitRule } from '../../types/paysplit';
import { ModalShell } from './ModalShell';

interface SplitRuleModalProps {
  open: boolean;
  onClose: () => void;
  editingRule?: SplitRule | null;
  presetWalletId?: string;
  presetBeneficiaryId?: string;
}

export const SplitRuleModal: React.FC<SplitRuleModalProps> = ({
  open,
  onClose,
  editingRule,
  presetWalletId,
  presetBeneficiaryId,
}) => {
  const { state, saveRule } = useAppState();
  const [name, setName] = useState('');
  // Kept as text so it can be cleared and retyped; clamped to 1-10 on blur and on save.
  const [priority, setPriority] = useState('1');
  const clampPriority = (v: string) => Math.min(10, Math.max(1, parseInt(v, 10) || 1));
  const [destinationType, setDestinationType] = useState<DestinationType>('WALLET');
  const [targetWalletId, setTargetWalletId] = useState('');
  const [beneficiaryId, setBeneficiaryId] = useState('');
  const [ruleType, setRuleType] = useState<RuleType>('FIXED_KOBO');
  const [valueInput, setValueInput] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // Two steps (FR-16): fill in the rule, then review it and explicitly confirm before anything is saved.
  const [step, setStep] = useState<'form' | 'review'>('form');
  const [reviewValue, setReviewValue] = useState(0);

  const latest = useRef({ wallets: state.wallets, beneficiaries: state.beneficiaries, rules: state.rules });
  latest.current = { wallets: state.wallets, beneficiaries: state.beneficiaries, rules: state.rules };

  useEffect(() => {
    if (editingRule) {
      setName(editingRule.name);
      setPriority(String(editingRule.priority));
      setDestinationType(editingRule.destinationType);
      setTargetWalletId(editingRule.targetWalletId ?? latest.current.wallets[0]?.id ?? '');
      setBeneficiaryId(editingRule.beneficiaryId ?? latest.current.beneficiaries[0]?.id ?? '');
      setRuleType(editingRule.ruleType);
      setValueInput(
        editingRule.ruleType === 'FIXED_KOBO'
          ? koboToNairaString(editingRule.value).replace(/,/g, '')
          : String(editingRule.value)
      );
    } else {
      const nextPriority =
        latest.current.rules.length > 0 ? Math.max(...latest.current.rules.map((r) => r.priority)) + 1 : 1;
      setName('');
      setPriority(String(nextPriority));
      if (presetBeneficiaryId) {
        setDestinationType('BENEFICIARY');
        setBeneficiaryId(presetBeneficiaryId);
        setTargetWalletId(latest.current.wallets[0]?.id ?? '');
      } else {
        setDestinationType('WALLET');
        setTargetWalletId(presetWalletId ?? latest.current.wallets[0]?.id ?? '');
        setBeneficiaryId(latest.current.beneficiaries[0]?.id ?? '');
      }
      setRuleType('FIXED_KOBO');
      setValueInput('30000');
    }
    setError(null);
    setStep('form');
  // Reset ONLY when the modal opens or a different rule is being edited. Depending on the data arrays here made the
  // form clear itself whenever the background refresh delivered a fresh copy of them.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editingRule?.id, open, presetWalletId, presetBeneficiaryId]);

  // If wallets/beneficiaries arrive after the modal opened, fill only EMPTY selections; never touch what the user typed.
  useEffect(() => {
    setTargetWalletId((cur) => cur || state.wallets[0]?.id || '');
    setBeneficiaryId((cur) => cur || state.beneficiaries[0]?.id || '');
  }, [state.wallets, state.beneficiaries]);

  // One rule per destination (FR-14): spot a clash up front instead of failing at the server.
  const existingRuleForDestination = state.rules.find(
    (r) =>
      r.id !== editingRule?.id &&
      (destinationType === 'WALLET' ? Boolean(targetWalletId) && r.targetWalletId === targetWalletId : Boolean(beneficiaryId) && r.beneficiaryId === beneficiaryId)
  );
  const destinationLabel =
    destinationType === 'WALLET'
      ? state.wallets.find((w) => w.id === targetWalletId)?.name ?? 'Wallet'
      : state.beneficiaries.find((b) => b.id === beneficiaryId)?.name ?? 'Beneficiary';
  const willBeDraft = state.user.kycStatus !== 'VERIFIED';

  const handleReview = (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (!name.trim()) {
      setError('Rule name is required.');
      return;
    }
    if (existingRuleForDestination) {
      setError(`"${destinationLabel}" already has a rule ("${existingRuleForDestination.name}"). Edit that rule instead of creating a second one.`);
      return;
    }
    if (destinationType === 'WALLET' && !targetWalletId) {
      setError('Please select or create a wallet first.');
      return;
    }
    if (destinationType === 'BENEFICIARY' && !beneficiaryId) {
      setError('Please select or add a beneficiary first.');
      return;
    }

    let finalValue = 0;
    if (ruleType === 'FIXED_KOBO') {
      finalValue = nairaToKobo(valueInput);
      if (finalValue <= 0) {
        setError('Fixed amount must be greater than ₦0.');
        return;
      }
    } else {
      const pct = Number(valueInput);
      if (!Number.isInteger(pct) || pct <= 0 || pct > 100) {
        setError('Percentage must be a whole number between 1 and 100.');
        return;
      }
      finalValue = pct;
    }

    setReviewValue(finalValue);
    setStep('review');
  };

  const handleConfirm = async () => {
    if (saving) return;
    setError(null);
    const finalValue = reviewValue;
    setSaving(true);
    try {
      await saveRule({
        id: editingRule?.id,
        name,
        priority: clampPriority(priority),
        ruleType,
        value: finalValue,
        destinationType,
        targetWalletId: destinationType === 'WALLET' ? targetWalletId : undefined,
        beneficiaryId: destinationType === 'BENEFICIARY' ? beneficiaryId : undefined,
      });
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save the rule');
      setStep('form');
    } finally {
      setSaving(false);
    }
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title={editingRule ? 'Edit Split Rule' : 'Create Split Rule'}
      subtitle="Priority 1 executes first. Percentages are computed from original salary inflow."
    >
      {step === 'review' ? (
        <div className="space-y-4">
          <p className="text-xs text-slate-600">Check the rule below. Nothing is saved until you confirm.</p>
          <dl className="divide-y divide-slate-100 rounded-2xl border border-[#E4E4E4] text-xs">
            {[
              ['Rule name', name.trim()],
              ['Destination', `${destinationType === 'WALLET' ? 'Wallet' : 'Beneficiary'} · ${destinationLabel}`],
              ['Method', ruleType === 'FIXED_KOBO' ? 'Fixed amount' : 'Percentage of the original salary'],
              ['Value', ruleType === 'FIXED_KOBO' ? formatKobo(reviewValue) : `${reviewValue}%`],
              ['Priority', `${clampPriority(priority)} (1 runs first)`],
            ].map(([k, v]) => (
              <div key={k} className="flex items-center justify-between px-3.5 py-2.5">
                <dt className="text-slate-500">{k}</dt>
                <dd className="font-semibold text-slate-900">{v}</dd>
              </div>
            ))}
          </dl>
          {willBeDraft && !editingRule && (
            <p className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
              Your identity isn't verified yet, so this rule will be saved as a <strong>draft</strong> and will not run. It can be activated once verification is approved.
            </p>
          )}
          {error && <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">{error}</div>}
          <div className="flex items-center gap-3 pt-1">
            <button type="button" onClick={() => setStep('form')} className="flex-1 rounded-xl border border-[#E4E4E4] bg-white py-2.5 text-sm font-medium text-slate-700 hover:bg-slate-50">
              Back
            </button>
            <button type="button" disabled={saving} onClick={() => void handleConfirm()} className="flex-1 rounded-xl bg-[#24A0ED] py-2.5 text-sm font-semibold text-white hover:bg-[#1B8CD4] disabled:opacity-60">
              {saving ? 'Saving…' : editingRule ? 'Confirm & save rule' : 'Confirm & add rule'}
            </button>
          </div>
        </div>
      ) : (
      <form onSubmit={handleReview} className="space-y-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div className="sm:col-span-2">
            <label htmlFor="f-splitrulemodal-rule-name-1" className="mb-1.5 block text-xs font-medium text-slate-700">Rule Name *</label>
            <input id="f-splitrulemodal-rule-name-1"
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Rent Reserve or Mom Allowance"
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            />
          </div>
          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Priority</label>
            <div className="flex items-stretch overflow-hidden rounded-xl border border-[#E4E4E4] focus-within:border-[#24A0ED]">
              <button
                type="button"
                aria-label="Decrease priority"
                onClick={() => setPriority(String(Math.max(1, clampPriority(priority) - 1)))}
                className="w-9 shrink-0 text-lg text-slate-600 hover:bg-slate-50"
              >
                −
              </button>
              <input
                type="text"
                inputMode="numeric"
                pattern="[0-9]*"
                aria-label="Priority"
                value={priority}
                onFocus={(e) => e.target.select()}
                onChange={(e) => setPriority(e.target.value.replace(/\D/g, '').slice(0, 2))}
                onBlur={() => setPriority(String(clampPriority(priority)))}
                className="min-w-0 flex-1 border-x border-[#E4E4E4] px-1 py-2.5 text-center text-sm text-slate-900 focus:outline-none"
              />
              <button
                type="button"
                aria-label="Increase priority"
                onClick={() => setPriority(String(Math.min(10, clampPriority(priority) + 1)))}
                className="w-9 shrink-0 text-lg text-slate-600 hover:bg-slate-50"
              >
                +
              </button>
            </div>
          </div>
        </div>

        {/* Destination Type Cards matching dashboard-6.svg */}
        <div>
          <label className="mb-1.5 block text-xs font-medium text-slate-700">Destination Type *</label>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <button
              type="button"
              onClick={() => setDestinationType('WALLET')}
              className={`flex items-start gap-2.5 rounded-2xl border p-3 text-left transition ${
                destinationType === 'WALLET'
                  ? 'border-slate-900 bg-[#F8FBFF]'
                  : 'border-[#E4E4E4] bg-white hover:bg-slate-50'
              }`}
            >
              <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-700">
                <Wallet className="h-4 w-4" />
              </div>
              <div>
                <div className="text-xs font-semibold text-slate-900">Move to Wallet</div>
                <div className="text-[11px] text-slate-500">Internal savings bucket</div>
              </div>
            </button>

            <button
              type="button"
              onClick={() => setDestinationType('BENEFICIARY')}
              className={`flex items-start gap-2.5 rounded-2xl border p-3 text-left transition ${
                destinationType === 'BENEFICIARY'
                  ? 'border-slate-900 bg-[#F8FBFF]'
                  : 'border-[#E4E4E4] bg-white hover:bg-slate-50'
              }`}
            >
              <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-700">
                <Users className="h-4 w-4" />
              </div>
              <div>
                <div className="text-xs font-semibold text-slate-900">Send to Beneficiary</div>
                <div className="text-[11px] text-slate-500">External bank payout</div>
              </div>
            </button>
          </div>
        </div>

        {/* Destination Selector */}
        {destinationType === 'WALLET' ? (
          <div>
            <label htmlFor="f-splitrulemodal-select-wallet-2" className="mb-1.5 block text-xs font-medium text-slate-700">Select Wallet *</label>
            <select id="f-splitrulemodal-select-wallet-2"
              value={targetWalletId}
              onChange={(e) => setTargetWalletId(e.target.value)}
              className="w-full rounded-xl border border-[#E4E4E4] bg-white px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            >
              {state.wallets.length === 0 ? (
                <option value="">No wallets available — create a wallet first</option>
              ) : (
                state.wallets.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name} (current bal: {formatKobo(w.balanceKobo)})
                  </option>
                ))
              )}
            </select>
          </div>
        ) : (
          <div>
            <label htmlFor="f-splitrulemodal-select-beneficiary-3" className="mb-1.5 block text-xs font-medium text-slate-700">Select Beneficiary *</label>
            <select id="f-splitrulemodal-select-beneficiary-3"
              value={beneficiaryId}
              onChange={(e) => setBeneficiaryId(e.target.value)}
              className="w-full rounded-xl border border-[#E4E4E4] bg-white px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            >
              {state.beneficiaries.length === 0 ? (
                <option value="">No beneficiaries available — add one first</option>
              ) : (
                state.beneficiaries.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name} ({b.bankName})
                  </option>
                ))
              )}
            </select>
          </div>
        )}

        {/* Allocation Method & Value */}
        <div>
          <label className="mb-1.5 block text-xs font-medium text-slate-700">Allocation Method & Value *</label>
          <div className="mb-2 inline-flex rounded-xl border border-[#E4E4E4] bg-slate-50 p-1">
            <button
              type="button"
              onClick={() => setRuleType('FIXED_KOBO')}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                ruleType === 'FIXED_KOBO' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
              }`}
            >
              Fixed Amount (₦)
            </button>
            <button
              type="button"
              onClick={() => setRuleType('PERCENT_OF_SALARY')}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                ruleType === 'PERCENT_OF_SALARY' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
              }`}
            >
              Percentage (%)
            </button>
          </div>

          <input
            type="text"
            required
            value={valueInput}
            onChange={(e) => setValueInput(e.target.value)}
            placeholder={ruleType === 'FIXED_KOBO' ? 'e.g. 50000' : 'e.g. 20'}
            className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
          />
        </div>

        {existingRuleForDestination && (
          <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
            "{destinationLabel}" already has a rule ("{existingRuleForDestination.name}"). A destination can only have one, so edit that rule instead.
          </div>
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
            disabled={Boolean(existingRuleForDestination)}
            className="flex-1 rounded-xl bg-[#24A0ED] py-2.5 text-sm font-semibold text-white hover:bg-[#1B8CD4] disabled:opacity-60"
          >
            Review rule
          </button>
        </div>
      </form>
      )}
    </ModalShell>
  );
};

import React, { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, CheckCircle2, Play, ShieldAlert } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { getStoredAccessToken, previewSplitApi, SplitPreview } from '../../api/client';
import { useAppState } from '../../context/AppStateContext';
import { buildAllocationPlan } from '../../lib/allocationEngine';
import { formatKobo } from '../../lib/money';
import { ModalShell } from './ModalShell';

interface RunSplitModalProps {
  open: boolean;
  onClose: () => void;
  onOpenPayIn: () => void;
  onExecuted?: (summary: string) => void;
}

export const RunSplitModal: React.FC<RunSplitModalProps> = ({
  open,
  onClose,
  onOpenPayIn,
  onExecuted,
}) => {
  const { state, executeSplitRun } = useAppState();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);

  const real = Boolean(getStoredAccessToken());
  const [preview, setPreview] = useState<SplitPreview | null>(null);
  const [running, setRunning] = useState(false);

  // Real session: the server is the source of truth for what a run would do right now.
  useEffect(() => {
    if (!open || !real) return undefined;
    let cancelled = false;
    setPreview(null);
    setError(null);
    previewSplitApi()
      .then((p) => !cancelled && setPreview(p))
      .catch((err: unknown) => !cancelled && setError(err instanceof Error ? err.message : 'Could not load the preview'));
    return () => {
      cancelled = true;
    };
  }, [open, real]);

  const isVerified = state.user.kycStatus === 'VERIFIED';
  const activeRules = state.rules.filter((r) => r.status === 'ACTIVE');

  const localPlan = useMemo(
    () => buildAllocationPlan(Math.max(0, state.salaryBalanceKobo), state.rules, state.wallets),
    [state.salaryBalanceKobo, state.rules, state.wallets]
  );

  // One shape for both modes so the layout below doesn't care where the numbers come from.
  const livePlan = real
    ? {
        originalSalaryKobo: preview?.availableKobo ?? 0,
        totalAllocatedKobo: preview?.totalAllocatedKobo ?? 0,
        remainingKobo: preview?.remainingKobo ?? 0,
        allocated: (preview?.lines ?? [])
          .filter((l) => l.status !== 'Skipped')
          .map((l) => ({ ruleId: l.ruleId, ruleName: `${l.ruleName} → ${l.destinationLabel}`, destinationType: l.destinationType, amountKobo: l.actualKobo, requestedKobo: l.requestedKobo })),
        skipped: (preview?.lines ?? [])
          .filter((l) => l.status === 'Skipped')
          .map((l) => ({ ruleId: l.ruleId, ruleName: l.ruleName, requiredKobo: l.requestedKobo, availableKobo: l.availableKobo ?? 0, reason: l.reason })),
      }
    : { ...localPlan, skipped: localPlan.skipped.map((k) => ({ ...k, reason: (k.reason === 'TARGET_REACHED' ? 'Skipped — Wallet target reached' : null) as string | null })) };
  const hasBalance = real ? (preview?.availableKobo ?? 0) > 0 || preview === null : state.salaryBalanceKobo > 0;

  const handleRun = async () => {
    if (running) return;
    setError(null);
    setRunning(true);
    try {
      const res = await executeSplitRun();
      if (!res.ok) {
        setError(res.error ?? 'Split run failed');
        return;
      }
      if (real) {
        const note = res.serverStatus === 'Pending' ? ' Bank transfers to beneficiaries are held as pending.' : '';
        onExecuted?.(`Split ${(res.serverStatus ?? 'completed').toLowerCase()}: allocated ${formatKobo(res.allocatedKobo ?? 0)}.${note}`);
      } else {
        const allocatedText = formatKobo(res.plan?.totalAllocatedKobo ?? 0);
        onExecuted?.(`Executed split run: allocated ${allocatedText} across ${res.plan?.allocated.length ?? 0} rules.`);
      }
      onClose();
    } finally {
      setRunning(false);
    }
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title="Run Salary Split Now"
      subtitle="Live deterministic preview of your priority-ordered allocation plan"
      maxWidthClass="max-w-xl"
    >
      {!isVerified ? (
        <div className="space-y-4">
          <div className="flex items-start gap-3 rounded-2xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
            <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-600" />
            <div>
              <p className="font-semibold">KYC Verification Required</p>
              <p className="mt-1 text-xs text-amber-800">
                Your split rules are saved, but automated and manual disbursements remain locked until you complete Nigeria BVN or NIN verification.
              </p>
            </div>
          </div>
          <div className="flex gap-3">
            <button
              type="button"
              onClick={onClose}
              className="flex-1 rounded-xl border border-[#E4E4E4] bg-white py-2.5 text-sm font-medium text-slate-700"
            >
              Close
            </button>
            <button
              type="button"
              onClick={() => {
                onClose();
                navigate('/kyc');
              }}
              className="flex-1 rounded-xl bg-[#24A0ED] py-2.5 text-sm font-semibold text-white hover:bg-[#1B8CD4]"
            >
              Complete KYC Onboarding
            </button>
          </div>
        </div>
      ) : !hasBalance ? (
        <div className="space-y-4">
          <div className="flex items-start gap-3 rounded-2xl border border-slate-200 bg-[#F8FBFF] p-4 text-sm text-slate-800">
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-[#24A0ED]" />
            <div>
              <p className="font-semibold">{real ? 'No unsplit salary available' : 'Salary Account Balance is ₦0'}</p>
              <p className="mt-1 text-xs text-slate-600">
                {real
                  ? 'All salary payments received so far have already been split. A new payment will appear here.'
                  : 'Credit your salary account via Simulate Salary Pay-In before executing your split rules.'}
              </p>
            </div>
          </div>
          <div className="flex gap-3">
            <button
              type="button"
              onClick={onClose}
              className="flex-1 rounded-xl border border-[#E4E4E4] bg-white py-2.5 text-sm font-medium text-slate-700"
            >
              Close
            </button>
            <button
              type="button"
              onClick={() => {
                onClose();
                onOpenPayIn();
              }}
              className="flex-1 rounded-xl bg-[#24A0ED] py-2.5 text-sm font-semibold text-white hover:bg-[#1B8CD4]"
            >
              Simulate Salary Pay-In
            </button>
          </div>
        </div>
      ) : (
        <div className="space-y-4">
          {/* Summary KPI strip */}
          <div className="grid grid-cols-3 gap-2.5">
            <div className="rounded-2xl border border-[#E4E4E4] bg-[#F8FBFF] p-3">
              <p className="text-[11px] text-slate-500">Available Salary</p>
              <p className="mt-1 text-base font-bold text-slate-900">{formatKobo(livePlan.originalSalaryKobo)}</p>
            </div>
            <div className="rounded-2xl border border-[#E4E4E4] bg-[#F8FBFF] p-3">
              <p className="text-[11px] text-slate-500">Will Allocate</p>
              <p className="mt-1 text-base font-bold text-[#24A0ED]">{formatKobo(livePlan.totalAllocatedKobo)}</p>
            </div>
            <div className="rounded-2xl border border-[#E4E4E4] bg-[#F8FBFF] p-3">
              <p className="text-[11px] text-slate-500">Remaining</p>
              <p className="mt-1 text-base font-bold text-emerald-600">{formatKobo(livePlan.remainingKobo)}</p>
            </div>
          </div>

          {/* Rules breakdown */}
          {(real ? (preview?.lines.length ?? 0) === 0 && preview !== null : activeRules.length === 0) ? (
            <p className="rounded-2xl border border-dashed border-slate-200 py-6 text-center text-xs text-slate-500">
              No active split rules found. Add or unpause a rule to run a split.
            </p>
          ) : (
            <div className="space-y-2">
              <p className="text-xs font-semibold text-slate-700">Execution Order</p>
              <div className="max-h-56 space-y-2 overflow-y-auto pr-1">
                {livePlan.allocated.map((item, idx) => (
                  <div
                    key={item.ruleId}
                    className="flex items-center justify-between rounded-xl border border-slate-200 bg-white px-3.5 py-2.5"
                  >
                    <div className="flex items-center gap-2.5">
                      <CheckCircle2 className="h-4 w-4 text-emerald-500" />
                      <div>
                        <p className="text-xs font-semibold text-slate-900">
                          #{idx + 1} {item.ruleName}
                        </p>
                        <p className="text-[11px] text-slate-500">
                          {item.destinationType === 'WALLET' ? 'Wallet Transfer' : 'External Beneficiary Payout'}
                        </p>
                        {item.requestedKobo !== undefined && item.requestedKobo > item.amountKobo && (
                          <p className="text-[11px] text-amber-700">
                            Capped at the wallet target: asked {formatKobo(item.requestedKobo)}, the rest stays in your salary account.
                          </p>
                        )}
                      </div>
                    </div>
                    <span className="text-xs font-bold text-slate-900">{formatKobo(item.amountKobo)}</span>
                  </div>
                ))}

                {livePlan.skipped.map((skip) => (
                  <div
                    key={skip.ruleId}
                    className="flex items-center justify-between rounded-xl border border-amber-200 bg-amber-50/70 px-3.5 py-2.5"
                  >
                    <div className="flex items-center gap-2.5">
                      <AlertTriangle className="h-4 w-4 text-amber-600" />
                      <div>
                        <p className="text-xs font-semibold text-amber-950">{skip.ruleName} (Skipped)</p>
                        <p className="text-[11px] text-amber-800">
                          {skip.reason && skip.reason !== 'Skipped — Insufficient Funds'
                            ? skip.reason
                            : `Needs ${formatKobo(skip.requiredKobo)}, only ${formatKobo(skip.availableKobo)} left`}
                        </p>
                      </div>
                    </div>
                    <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-800">
                      {skip.reason?.includes('target') ? 'TARGET REACHED' : 'INSUFFICIENT'}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {error && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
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
              type="button"
              disabled={livePlan.allocated.length === 0 || running || (real && !preview?.canRun)}
              onClick={handleRun}
              className="inline-flex flex-1 items-center justify-center gap-2 rounded-xl bg-[#24A0ED] py-2.5 text-sm font-semibold text-white hover:bg-[#1B8CD4] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Play className="h-4 w-4 fill-current" />
              {running ? 'Splitting…' : 'Confirm & Execute Split'}
            </button>
          </div>
        </div>
      )}
    </ModalShell>
  );
};

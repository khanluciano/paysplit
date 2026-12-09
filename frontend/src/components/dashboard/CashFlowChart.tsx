import React, { useEffect, useMemo, useState } from 'react';
import { CashFlow, getCashFlowApi, getStoredAccessToken } from '../../api/client';
import { formatKobo } from '../../lib/money';
import { LedgerTransaction } from '../../types/paysplit';

interface CashFlowChartProps {
  transactions: LedgerTransaction[];
  headlineBalanceKobo: number;
}

const MONTHS = ['Jun 25', 'Jul 25', 'Aug 25', 'Sep 25', 'Oct 25', 'Nov 25', 'Dec 25'];

export const CashFlowChart: React.FC<CashFlowChartProps> = ({
  transactions,
  headlineBalanceKobo,
}) => {
  const real = Boolean(getStoredAccessToken());
  const [hoveredIdx, setHoveredIdx] = useState<number>(real ? 5 : 4);
  const [range, setRange] = useState<'6M' | '12M'>('6M');

  // Real session: the bars are the server's monthly totals (salary in, wallets, beneficiaries) rather than a sketch.
  const [serverData, setServerData] = useState<CashFlow | null>(null);
  const latestId = transactions[0]?.id ?? '';
  useEffect(() => {
    if (!real) return undefined;
    let cancelled = false;
    getCashFlowApi(range)
      .then((d) => !cancelled && setServerData(d))
      .catch(() => undefined); // keep whatever is shown if a refresh fails
    return () => {
      cancelled = true;
    };
  }, [real, range, latestId]);

  const bars = useMemo(() => {
    if (real) {
      return (serverData?.months ?? []).map((m) => ({
        label: m.label,
        walletKobo: m.toWalletsKobo,
        beneficiaryKobo: m.toBeneficiariesKobo,
        heldKobo: m.pendingToBeneficiariesKobo,
      }));
    }
    const walletSum = transactions
      .filter((t) => t.kind === 'WALLET_SPLIT' && t.status === 'Success')
      .reduce((acc, t) => acc + t.amountKobo, 0);
    const benSum = transactions
      .filter((t) => t.kind === 'BENEFICIARY_PAYOUT' && t.status === 'Success')
      .reduce((acc, t) => acc + t.amountKobo, 0);

    const hasActivity = transactions.length > 0;
    const baseWallet = hasActivity ? Math.max(15_000_000, walletSum) : 0;
    const baseBen = hasActivity ? Math.max(8_000_000, benSum) : 0;

    const weights = [0.72, 0.55, 0.88, 0.62, 1.0, 0.94, 0.78];
    return MONTHS.map((label, idx) => ({
      label,
      walletKobo: Math.round(baseWallet * weights[idx]),
      beneficiaryKobo: Math.round(baseBen * weights[(idx + 2) % weights.length]),
      heldKobo: 0,
    }));
  }, [transactions, real, serverData]);

  const hasData = real
    ? Boolean(serverData && (serverData.totals.salaryReceivedKobo > 0 || serverData.totals.distributedKobo > 0 || serverData.totals.pendingKobo > 0))
    : transactions.length > 0;

  const maxWallet = Math.max(1, ...bars.map((b) => b.walletKobo));
  const maxBen = Math.max(1, ...bars.map((b) => b.beneficiaryKobo));
  const activeBar = bars[hoveredIdx] ?? bars[0];

  return (
    <div className="rounded-2xl border border-[#E4E4E4] bg-white p-5 shadow-card">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <p className="text-sm font-medium text-slate-700">Salary Allocation & Split Cash Flow</p>
          <div className="mt-1.5 flex items-baseline gap-2.5">
            <span className="text-2xl font-bold text-slate-900">{formatKobo(headlineBalanceKobo)}</span>
            {!real && transactions.length > 0 && (
              <>
                <span className="text-xs font-medium text-emerald-600">+18%</span>
                <span className="text-xs text-slate-400">from last month</span>
              </>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-4">
          <div className="flex items-center gap-3 text-xs text-slate-600">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-[#24A0ED]" />
              Wallets
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-slate-900" />
              Beneficiaries
            </span>
          </div>

          <select
            value={range}
            onChange={(e) => setRange(e.target.value as '6M' | '12M')}
            className="rounded-xl border border-[#E4E4E4] bg-white px-3 py-1.5 text-xs font-medium text-slate-700 focus:outline-none"
          >
            <option value="6M">{real ? 'Last 6 Months' : 'Jun 25 - Dec 25'}</option>
            <option value="12M">Last 12 Months</option>
          </select>
        </div>
      </div>

      {/* Diverging / Stacked Visual matching dashboard.png */}
      <div className="relative mt-6">
        <div className="grid h-60 items-center gap-2 border-b border-slate-100 pb-4" style={{ gridTemplateColumns: `repeat(${Math.max(1, bars.length)}, minmax(0, 1fr))` }}>
          {bars.map((bar, idx) => {
            const topPct = hasData ? (bar.walletKobo > 0 ? Math.max(12, Math.round((bar.walletKobo / maxWallet) * 85)) : 0) : 0;
            const botPct = hasData ? (bar.beneficiaryKobo > 0 ? Math.max(10, Math.round((bar.beneficiaryKobo / maxBen) * 70)) : 0) : 0;
            const isHovered = hoveredIdx === idx;

            return (
              <button
                key={bar.label}
                type="button"
                onMouseEnter={() => setHoveredIdx(idx)}
                onClick={() => setHoveredIdx(idx)}
                className="group relative flex h-full flex-col items-center justify-center focus:outline-none"
              >
                {/* Upper (Wallet inflows) */}
                <div className="flex h-1/2 w-full items-end justify-center pb-1">
                  <div
                    className={`w-full max-w-[44px] rounded-t-lg border-t-2 transition-all ${
                      isHovered
                        ? 'border-[#24A0ED] bg-gradient-to-b from-[#24A0ED] to-[#5BB9F4]'
                        : 'border-[#24A0ED] bg-gradient-to-b from-[#DDF1FE] to-white'
                    }`}
                    style={{ height: `${topPct}%` }}
                  />
                </div>

                {/* Zero Axis Line */}
                <div className="w-full border-t border-dashed border-slate-300" />

                {/* Lower (Beneficiary payouts) */}
                <div className="flex h-1/2 w-full items-start justify-center pt-1">
                  <div
                    className={`w-full max-w-[44px] rounded-b-lg border-b-2 transition-all ${
                      isHovered
                        ? 'border-slate-900 bg-slate-900'
                        : 'border-slate-800 bg-gradient-to-t from-slate-200/80 to-white'
                    }`}
                    style={{ height: `${botPct}%` }}
                  />
                </div>

                <span className={`mt-2 text-[11px] ${isHovered ? 'font-semibold text-slate-900' : 'text-slate-500'}`}>
                  {bar.label}
                </span>
              </button>
            );
          })}
        </div>

        {/* Tooltip summary */}
        {hasData && activeBar && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#E4E4E4] bg-[#F8FBFF] px-3.5 py-2 text-xs">
            <span className="font-medium text-slate-700">{activeBar.label} Snapshot</span>
            <div className="flex items-center gap-4">
              <span className="font-semibold text-[#24A0ED]">
                +{formatKobo(activeBar.walletKobo)} <span className="font-normal text-slate-500">Wallets</span>
              </span>
              <span className="font-semibold text-slate-900">
                -{formatKobo(activeBar.beneficiaryKobo)} <span className="font-normal text-slate-500">Beneficiaries</span>
              </span>
              {activeBar.heldKobo > 0 && (
                <span className="font-semibold text-amber-700">
                  {formatKobo(activeBar.heldKobo)} <span className="font-normal text-slate-500">held, not yet sent</span>
                </span>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

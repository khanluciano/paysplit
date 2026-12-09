import React, { useEffect, useState } from 'react';
import { ChevronRight, Upload } from 'lucide-react';
import { Link } from 'react-router-dom';
import { CashFlowChart } from '../components/dashboard/CashFlowChart';
import { PartitionRing } from '../components/dashboard/PartitionRing';
import { PageHeader } from '../components/layout/PageHeader';
import { CashFlow, downloadStatementApi, getCashFlowApi, getStoredAccessToken } from '../api/client';
import { useAppState } from '../context/AppStateContext';
import { saveBlob } from '../lib/download';
import { exportTransactionsCsv } from '../lib/csvExport';
import { formatKobo } from '../lib/money';

export const AnalyticsPage: React.FC = () => {
  const { state } = useAppState();
  const real = Boolean(getStoredAccessToken());
  const [totals, setTotals] = useState<CashFlow['totals'] | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const latestId = state.transactions[0]?.id ?? '';

  // Real session: the headline numbers come from the server's ledger-derived totals (last 12 months).
  useEffect(() => {
    if (!real) return undefined;
    let cancelled = false;
    getCashFlowApi('12M')
      .then((d) => !cancelled && setTotals(d.totals))
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [real, latestId]);

  const exportStatement = async () => {
    setExportError(null);
    try {
      const { blob, filename } = await downloadStatementApi('csv');
      saveBlob(blob, filename);
    } catch (err) {
      setExportError(err instanceof Error ? err.message : 'Could not export');
    }
  };

  const inflowTxs = state.transactions.filter((t) => t.kind === 'SALARY_INFLOW' && t.status === 'Success');
  const localInflowKobo = inflowTxs.reduce((acc, t) => acc + t.amountKobo, 0);
  const totalInflowKobo = real && totals ? totals.salaryReceivedKobo : localInflowKobo;

  const distributedTxs = state.transactions.filter(
    (t) => (t.kind === 'WALLET_SPLIT' || t.kind === 'BENEFICIARY_PAYOUT') && t.status === 'Success'
  );
  const totalDistributedKobo = real && totals ? totals.distributedKobo : distributedTxs.reduce((acc, t) => acc + t.amountKobo, 0);
  const skippedCount = state.transactions.filter((t) => t.status === 'Skipped').length;

  const totalExecAttempts = distributedTxs.length + skippedCount;
  const successRate =
    real && totals
      ? totals.runsTotal > 0
        ? Math.round((totals.runsSuccessful * 100) / totals.runsTotal)
        : 0
      : totalExecAttempts > 0
        ? Math.round((distributedTxs.length * 100) / totalExecAttempts)
        : 100;

  const walletsWithTargets = state.wallets.filter((w) => w.targetKobo && w.targetKobo > 0);
  const metTargets = walletsWithTargets.filter((w) => w.balanceKobo >= (w.targetKobo ?? 0)).length;
  const targetAttainmentPct =
    walletsWithTargets.length > 0 ? Math.round((metTargets * 100) / walletsWithTargets.length) : 0;

  return (
    <main className="mx-auto max-w-[1320px] px-4 py-6 sm:px-6">
      <PageHeader
        title="Analytics"
        breadcrumbs={[{ label: 'Dashboard', to: '/dashboard' }, { label: 'Analytics' }]}
        actions={
          <button
            type="button"
            onClick={() => (real ? void exportStatement() : exportTransactionsCsv(state.transactions, 'paysplit-analytics-statement.csv'))}
            className="inline-flex items-center gap-2 rounded-xl border border-[#E4E4E4] bg-white px-4 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Upload className="h-3.5 w-3.5" />
            Export
          </button>
        }
      />

      {exportError && (
        <p role="alert" className="mb-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">{exportError}</p>
      )}
      <div className="mb-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Link to="/transactions" className="ice-card rounded-2xl p-5">
          <div className="flex items-center justify-between text-xs font-medium text-slate-600">
            <span>Total Confirmed Inflow</span>
            <ChevronRight className="h-4 w-4 text-slate-400" />
          </div>
          <p className="mt-3 text-2xl font-bold text-slate-900">{formatKobo(totalInflowKobo)}</p>
          <div className="mt-3 flex items-center justify-between text-xs">
            <span className="text-slate-500">From {real && totals ? totals.paymentsReceived : inflowTxs.length} incoming payments</span>
            <span className="font-medium text-emerald-600">{real ? 'Confirmed only' : '100% Settled'}</span>
          </div>
        </Link>

        <Link to="/transactions" className="ice-card rounded-2xl p-5">
          <div className="flex items-center justify-between text-xs font-medium text-slate-600">
            <span>Total Funds Distributed</span>
            <ChevronRight className="h-4 w-4 text-slate-400" />
          </div>
          <p className="mt-3 text-2xl font-bold text-slate-900">{formatKobo(totalDistributedKobo)}</p>
          <div className="mt-3 flex items-center justify-between text-xs">
            <span className="text-slate-500">Automated across all rules</span>
            <span className="font-medium text-emerald-600">
              {totalInflowKobo > 0
                ? `${Math.min(100, Math.round((totalDistributedKobo * 100) / totalInflowKobo))}% ratio`
                : '0% ratio'}
            </span>
          </div>
        </Link>

        <Link to="/split-rules" className="ice-card rounded-2xl p-5">
          <div className="flex items-center justify-between text-xs font-medium text-slate-600">
            <span>Rule Execution Success</span>
            <ChevronRight className="h-4 w-4 text-slate-400" />
          </div>
          <p className="mt-3 text-2xl font-bold text-slate-900">{successRate}%</p>
          <div className="mt-3 flex items-center justify-between text-xs">
            <span className="text-slate-500">{real && totals ? `${totals.runsTotal} split runs` : `${skippedCount} condition skips`}</span>
            <span className="font-medium text-emerald-600">{real && totals ? `${totals.runsSuccessful} fully successful` : `${distributedTxs.length} Settled`}</span>
          </div>
        </Link>

        <Link to="/destinations" className="ice-card rounded-2xl p-5">
          <div className="flex items-center justify-between text-xs font-medium text-slate-600">
            <span>Monthly Target Attainment</span>
            <ChevronRight className="h-4 w-4 text-slate-400" />
          </div>
          <p className="mt-3 text-2xl font-bold text-slate-900">{targetAttainmentPct}%</p>
          <div className="mt-3 flex items-center justify-between text-xs">
            <span className="text-slate-500">{walletsWithTargets.length} targeted wallets</span>
            <span className="font-medium text-emerald-600">
              {metTargets} of {walletsWithTargets.length} Met
            </span>
          </div>
        </Link>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="lg:col-span-8">
          <CashFlowChart
            transactions={state.transactions}
            headlineBalanceKobo={state.salaryBalanceKobo}
          />
        </div>
        <div className="lg:col-span-4">
          <PartitionRing />
        </div>
      </div>
    </main>
  );
};

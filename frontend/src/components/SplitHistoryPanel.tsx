import React, { useCallback, useEffect, useState } from 'react';
import { ChevronDown, ChevronRight } from 'lucide-react';
import {
  getSplitExecutionApi,
  getSplitHistoryApi,
  getStoredAccessToken,
  SplitExecution,
  SplitExecutionDetail,
} from '../api/client';
import { formatKobo } from '../lib/money';

const STATUS_TONE: Record<string, string> = {
  Successful: 'bg-emerald-50 text-emerald-700',
  'Partially Completed': 'bg-amber-50 text-amber-700',
  Pending: 'bg-sky-50 text-sky-700',
  Failed: 'bg-rose-50 text-rose-700',
  Success: 'bg-emerald-50 text-emerald-700',
  Skipped: 'bg-amber-50 text-amber-700',
};

const Pill: React.FC<{ value: string }> = ({ value }) => (
  <span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${STATUS_TONE[value] ?? 'bg-slate-100 text-slate-600'}`}>
    {value}
  </span>
);

function when(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('en-NG', { dateStyle: 'medium', timeStyle: 'short' });
}

interface Props {
  /** Change this to re-read the history (e.g. when new transactions arrive). */
  refreshKey: string | number;
}

/** FR-20: every split run with an expandable per-rule breakdown. Real sessions only. */
export const SplitHistoryPanel: React.FC<Props> = ({ refreshKey }) => {
  const real = Boolean(getStoredAccessToken());
  const [runs, setRuns] = useState<SplitExecution[]>([]);
  const [total, setTotal] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, SplitExecutionDetail>>({});
  const [detailError, setDetailError] = useState<string | null>(null);
  const [pageSize, setPageSize] = useState(10);

  const load = useCallback(async () => {
    try {
      const res = await getSplitHistoryApi(1, pageSize);
      setRuns(res.items);
      setTotal(res.total);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load split history');
    } finally {
      setLoaded(true);
    }
  }, [pageSize]);

  useEffect(() => {
    if (real) void load();
  }, [real, load, refreshKey]);

  const toggle = async (id: string) => {
    if (openId === id) {
      setOpenId(null);
      return;
    }
    setOpenId(id);
    setDetailError(null);
    if (!details[id]) {
      try {
        const detail = await getSplitExecutionApi(id);
        setDetails((prev) => ({ ...prev, [id]: detail }));
      } catch (err) {
        setDetailError(err instanceof Error ? err.message : 'Could not load this run');
      }
    }
  };

  if (!real) return null;

  return (
    <section aria-labelledby="split-history-title" className="mt-6 rounded-3xl border border-[#E4E4E4] bg-white p-5 shadow-card">
      <h2 id="split-history-title" className="text-sm font-semibold text-slate-900">
        Split history
      </h2>
      <p className="mt-0.5 text-xs text-slate-500">
        Each run shows what was requested and what actually moved. Past runs stay accurate even if you later edit or delete a rule.
      </p>

      {error && <p role="alert" className="mt-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">{error}</p>}
      {loaded && !error && runs.length === 0 && (
        <p className="mt-4 rounded-2xl border border-dashed border-slate-200 py-8 text-center text-xs text-slate-500">
          No salary splits yet. Your first one appears here after a salary arrives or you press Run Now.
        </p>
      )}

      {runs.length > 0 && (
        <ul className="mt-4 divide-y divide-slate-100">
          {runs.map((run) => {
            const open = openId === run.id;
            const detail = details[run.id];
            return (
              <li key={run.id} className="py-3">
                <button
                  type="button"
                  aria-expanded={open}
                  onClick={() => void toggle(run.id)}
                  className="flex w-full flex-wrap items-center gap-x-4 gap-y-1 text-left text-xs"
                >
                  {open ? <ChevronDown className="h-4 w-4 text-slate-500" /> : <ChevronRight className="h-4 w-4 text-slate-500" />}
                  <span className="font-medium text-slate-900">{when(run.createdAt)}</span>
                  <Pill value={run.status} />
                  <span className="text-slate-500">{run.triggerType === 'AUTOMATIC' ? 'Automatic' : run.triggerType === 'MANUAL' ? 'Run Now' : 'Admin test'}</span>
                  <span className="ml-auto flex flex-wrap gap-x-4 text-slate-600">
                    <span>Salary {formatKobo(run.salaryAmountKobo)}</span>
                    <span>Wallets {formatKobo(run.totalWalletsKobo)}</span>
                    <span>Beneficiaries {formatKobo(run.totalBeneficiariesKobo)}</span>
                    <span className="font-semibold text-emerald-700">Left {formatKobo(run.remainingKobo)}</span>
                  </span>
                </button>

                {open && (
                  <div className="mt-3 overflow-x-auto rounded-2xl border border-slate-100">
                    {detailError && !detail && <p role="alert" className="p-3 text-xs text-rose-700">{detailError}</p>}
                    {!detail && !detailError && <p className="p-3 text-xs text-slate-500">Loading…</p>}
                    {detail && (
                      <table className="w-full min-w-[560px] text-left text-xs">
                        <thead>
                          <tr className="border-b border-slate-100 text-[11px] text-slate-400">
                            <th className="px-3 py-2 font-medium">#</th>
                            <th className="px-3 py-2 font-medium">Rule → destination</th>
                            <th className="px-3 py-2 font-medium">Requested</th>
                            <th className="px-3 py-2 font-medium">Moved</th>
                            <th className="px-3 py-2 font-medium">Status</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100">
                          {detail.items.map((item) => (
                            <tr key={`${item.ruleId}-${item.priority}-${item.ruleName}`}>
                              <td className="px-3 py-2">{item.priority}</td>
                              <td className="px-3 py-2">
                                <span className="font-medium text-slate-900">{item.ruleName}</span>
                                <span className="text-slate-500"> → {item.destinationLabel}</span>
                              </td>
                              <td className="px-3 py-2">{formatKobo(item.requestedKobo)}</td>
                              <td className="px-3 py-2 font-medium">{formatKobo(item.actualKobo)}</td>
                              <td className="px-3 py-2">
                                <Pill value={item.status} />
                                {item.reason && (
                                  <span className="ml-2 text-slate-500">
                                    {item.reason}
                                    {item.availableKobo !== null ? ` (${formatKobo(item.availableKobo)} available)` : ''}
                                  </span>
                                )}
                                {item.status === 'Pending' && <span className="ml-2 text-slate-500">held until the bank transfer is sent</span>}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {runs.length < total && (
        <button type="button" onClick={() => setPageSize((n) => n + 10)} className="mt-3 text-xs font-medium text-[#24A0ED] hover:underline">
          Show more ({total - runs.length} older)
        </button>
      )}
    </section>
  );
};

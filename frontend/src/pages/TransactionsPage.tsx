import React, { useEffect, useMemo, useState } from 'react';
import { ChevronLeft, ChevronRight, Search, Upload } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import { PageHeader } from '../components/layout/PageHeader';
import { ReceiptModal } from '../components/modals/ReceiptModal';
import { downloadStatementApi, getStoredAccessToken, listTransactionsApi } from '../api/client';
import { useAppState } from '../context/AppStateContext';
import { saveBlob } from '../lib/download';
import { fromServerTransaction, pageWindow } from '../lib/mapTransaction';
import { exportTransactionsCsv } from '../lib/csvExport';
import { formatDateTimeBadge, formatKobo } from '../lib/money';
import { LedgerTransaction } from '../types/paysplit';

const PAGE_SIZE = 8;

const pad = (n: number) => String(n).padStart(2, '0');
const isoDate = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

/** Downloads a ledger-reconciled salary-account statement for the chosen period (CSV or PDF). */
const StatementExport: React.FC = () => {
  const now = new Date();
  const [from, setFrom] = useState(isoDate(new Date(now.getFullYear(), now.getMonth(), 1)));
  const [to, setTo] = useState(isoDate(now));
  const [busy, setBusy] = useState<'csv' | 'pdf' | null>(null);
  const [error, setError] = useState<string | null>(null);

  const download = async (format: 'csv' | 'pdf') => {
    setBusy(format);
    setError(null);
    try {
      const { blob, filename } = await downloadStatementApi(format, from, to);
      saveBlob(blob, filename);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not create the statement');
    } finally {
      setBusy(null);
    }
  };

  const dateClass = 'rounded-xl border border-[#E4E4E4] bg-white px-2.5 py-2 text-xs text-slate-800 focus:border-[#24A0ED] focus:outline-none';
  return (
    <div className="flex flex-col items-end gap-1.5">
      <div className="flex flex-wrap items-center justify-end gap-2">
        <label className="text-[11px] text-slate-500">
          From <input type="date" value={from} max={to} onChange={(e) => setFrom(e.target.value)} className={dateClass} />
        </label>
        <label className="text-[11px] text-slate-500">
          To <input type="date" value={to} min={from} onChange={(e) => setTo(e.target.value)} className={dateClass} />
        </label>
        {(['csv', 'pdf'] as const).map((format) => (
          <button
            key={format}
            type="button"
            disabled={busy !== null || !from || !to}
            onClick={() => void download(format)}
            className="inline-flex items-center gap-2 rounded-xl bg-[#24A0ED] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#1B8CD4] disabled:opacity-60"
          >
            <Upload className="h-3.5 w-3.5" />
            {busy === format ? 'Preparing…' : `Statement ${format.toUpperCase()}`}
          </button>
        ))}
      </div>
      {error && <p role="alert" className="text-[11px] text-rose-600">{error}</p>}
    </div>
  );
};

export const TransactionsPage: React.FC = () => {
  const { state } = useAppState();
  const [searchParams] = useSearchParams();
  const [filter, setFilter] = useState<'ALL' | 'WALLET' | 'BENEFICIARY'>('ALL');
  const [search, setSearch] = useState(searchParams.get('q') ?? '');
  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState('');
  const [destination, setDestination] = useState(''); // "w:<id>" or "b:<id>"
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [selectedTx, setSelectedTx] = useState<LedgerTransaction | null>(null);

  // Real session: the server filters, searches and pages (the app only holds the latest 50 in memory).
  const real = Boolean(getStoredAccessToken());
  const [serverRows, setServerRows] = useState<LedgerTransaction[]>([]);
  const [serverTotal, setServerTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [debouncedSearch, setDebouncedSearch] = useState(search);
  const latestId = state.transactions[0]?.id ?? '';

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search), 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    if (!real) return undefined;
    let cancelled = false;
    setLoading(true);
    listTransactionsApi({
      kind: filter === 'WALLET' ? 'WALLET_SPLIT,WALLET_TO_SALARY' : filter === 'BENEFICIARY' ? 'BENEFICIARY_PAYOUT' : undefined,
      q: debouncedSearch.trim() || undefined,
      status: statusFilter || undefined,
      walletId: destination.startsWith('w:') ? destination.slice(2) : undefined,
      beneficiaryId: destination.startsWith('b:') ? destination.slice(2) : undefined,
      from: dateFrom || undefined,
      to: dateTo || undefined,
      page,
      pageSize: PAGE_SIZE,
    })
      .then((res) => {
        if (cancelled) return;
        setServerRows(res.items.map(fromServerTransaction));
        setServerTotal(res.total);
        setLoadError(null);
      })
      .catch((err: unknown) => !cancelled && setLoadError(err instanceof Error ? err.message : 'Could not load transactions'))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
    // latestId: refetch when a new transaction (e.g. a salary or split) arrives.
  }, [real, filter, debouncedSearch, statusFilter, destination, dateFrom, dateTo, page, latestId]);

  const localFiltered = useMemo(() => {
    return state.transactions
      .filter((tx) => {
        if (filter === 'WALLET') return tx.kind === 'WALLET_SPLIT' || tx.kind === 'WALLET_TO_SALARY';
        if (filter === 'BENEFICIARY') return tx.kind === 'BENEFICIARY_PAYOUT';
        return true;
      })
      .filter((tx) => !statusFilter || tx.status === statusFilter)
      .filter((tx) => !destination || tx.walletId === destination.slice(2) || tx.beneficiaryId === destination.slice(2))
      .filter((tx) => !dateFrom || tx.dateIso.slice(0, 10) >= dateFrom)
      .filter((tx) => !dateTo || tx.dateIso.slice(0, 10) <= dateTo)
      .filter((tx) => {
        if (!search.trim()) return true;
        const q = search.toLowerCase();
        return (
          tx.reference.toLowerCase().includes(q) ||
          tx.destinationLabel.toLowerCase().includes(q) ||
          tx.category.toLowerCase().includes(q)
        );
      });
  }, [state.transactions, filter, search, statusFilter, destination, dateFrom, dateTo]);




  const total = real ? serverTotal : localFiltered.length;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const rows = real ? serverRows : localFiltered.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

  return (
    <main className="mx-auto max-w-[1320px] px-4 py-6 sm:px-6">
      <PageHeader
        title="Transactions"
        breadcrumbs={[{ label: 'Dashboard', to: '/dashboard' }, { label: 'Transactions' }]}
        actions={
          real ? (
            <StatementExport />
          ) : (
            <button
              type="button"
              onClick={() => exportTransactionsCsv(localFiltered)}
              className="inline-flex items-center gap-2 rounded-xl bg-[#24A0ED] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
            >
              <Upload className="h-3.5 w-3.5" />
              Export Statement CSV
            </button>
          )
        }
      />

      <div className="rounded-2xl border border-[#E4E4E4] bg-white p-5 shadow-card">
        <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <h2 className="text-sm font-semibold text-slate-900">Transaction & Splits History</h2>

          <div className="flex flex-wrap items-center gap-2.5">
            <div className="relative">
              <Search className="absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-400" />
              <input
                type="text"
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(1);
                }}
                placeholder="Search"
                className="w-44 rounded-xl border border-[#E4E4E4] py-1.5 pl-8 pr-3 text-xs focus:border-[#24A0ED] focus:outline-none"
              />
            </div>

            <div className="inline-flex rounded-xl border border-[#E4E4E4] bg-slate-50 p-0.5 text-xs">
              {(
                [
                  { id: 'ALL', label: 'All' },
                  { id: 'WALLET', label: 'Wallet' },
                  { id: 'BENEFICIARY', label: 'Beneficiary' },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => {
                    setFilter(tab.id);
                    setPage(1);
                  }}
                  className={`rounded-lg px-3 py-1 font-medium transition ${
                    filter === tab.id ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="mb-4 flex flex-wrap items-end gap-2.5 border-b border-slate-100 pb-4">
          <label className="text-[11px] text-slate-500">
            Status
            <select
              value={statusFilter}
              onChange={(e) => { setStatusFilter(e.target.value); setPage(1); }}
              className="mt-1 block rounded-xl border border-[#E4E4E4] bg-white px-2.5 py-2 text-xs text-slate-800 focus:border-[#24A0ED] focus:outline-none"
            >
              <option value="">All statuses</option>
              {['Success', 'Pending', 'Retrying', 'Failed', 'Reversed', 'Skipped'].map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </select>
          </label>
          <label className="text-[11px] text-slate-500">
            Wallet or beneficiary
            <select
              value={destination}
              onChange={(e) => { setDestination(e.target.value); setPage(1); }}
              className="mt-1 block max-w-[200px] rounded-xl border border-[#E4E4E4] bg-white px-2.5 py-2 text-xs text-slate-800 focus:border-[#24A0ED] focus:outline-none"
            >
              <option value="">All destinations</option>
              {state.wallets.map((w) => (<option key={w.id} value={`w:${w.id}`}>Wallet · {w.name}</option>))}
              {state.beneficiaries.map((b) => (<option key={b.id} value={`b:${b.id}`}>Beneficiary · {b.name}</option>))}
            </select>
          </label>
          <label className="text-[11px] text-slate-500">
            From
            <input type="date" value={dateFrom} max={dateTo || undefined} onChange={(e) => { setDateFrom(e.target.value); setPage(1); }}
              className="mt-1 block rounded-xl border border-[#E4E4E4] bg-white px-2.5 py-2 text-xs text-slate-800 focus:border-[#24A0ED] focus:outline-none" />
          </label>
          <label className="text-[11px] text-slate-500">
            To
            <input type="date" value={dateTo} min={dateFrom || undefined} onChange={(e) => { setDateTo(e.target.value); setPage(1); }}
              className="mt-1 block rounded-xl border border-[#E4E4E4] bg-white px-2.5 py-2 text-xs text-slate-800 focus:border-[#24A0ED] focus:outline-none" />
          </label>
          {(statusFilter || destination || dateFrom || dateTo) && (
            <button
              type="button"
              onClick={() => { setStatusFilter(''); setDestination(''); setDateFrom(''); setDateTo(''); setPage(1); }}
              className="rounded-xl border border-[#E4E4E4] px-3 py-2 text-xs font-medium text-slate-600 hover:bg-slate-50"
            >
              Clear filters
            </button>
          )}
        </div>

        {rows.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-200 py-14 text-center">
            {loadError ? (
              <p role="alert" className="text-sm font-semibold text-rose-700">{loadError}</p>
            ) : loading ? (
              <p role="status" className="text-sm text-slate-500">Loading transactions…</p>
            ) : (
              <>
                <p className="text-sm font-semibold text-slate-800">No matching transactions</p>
                <p className="mt-1 text-xs text-slate-500">Try clearing your filter or simulate a salary pay-in.</p>
              </>
            )}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-100 text-[11px] font-medium text-slate-400">
                  <th className="py-2.5 pr-3">Reference</th>
                  <th className="py-2.5 px-3">Destination</th>
                  <th className="py-2.5 px-3">Category</th>
                  <th className="py-2.5 px-3">Date</th>
                  <th className="py-2.5 px-3">Status</th>
                  <th className="py-2.5 pl-3 text-right">Amount</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {rows.map((tx) => (
                  <tr
                    key={tx.id}
                    onClick={() => setSelectedTx(tx)}
                    onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSelectedTx(tx); } }}
                    tabIndex={0}
                    aria-label={`Open transaction ${tx.reference}`}
                    className="cursor-pointer transition hover:bg-slate-50/80 focus:bg-slate-50 focus:outline-none"
                  >
                    <td className="py-3.5 pr-3 font-mono text-[11px] text-slate-600">{tx.reference}</td>
                    <td className="py-3.5 px-3 font-medium text-slate-900">{tx.destinationLabel}</td>
                    <td className="py-3.5 px-3">
                      <span className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-600">
                        {tx.category}
                      </span>
                    </td>
                    <td className="py-3.5 px-3 text-slate-500">{formatDateTimeBadge(tx.dateIso)}</td>
                    <td className="py-3.5 px-3">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                          tx.status === 'Success'
                            ? 'bg-emerald-50 text-emerald-700'
                            : tx.status === 'Pending' || tx.status === 'Retrying'
                            ? 'bg-sky-50 text-sky-700'
                            : tx.status === 'Skipped'
                            ? 'bg-amber-50 text-amber-700'
                            : 'bg-rose-50 text-rose-700'
                        }`}
                      >
                        {tx.status}
                      </span>
                    </td>
                    <td
                      className={`py-3.5 pl-3 text-right font-semibold ${
                        tx.signedDisplayKobo > 0
                          ? 'text-emerald-600'
                          : tx.kind === 'BENEFICIARY_PAYOUT'
                          ? 'text-rose-600'
                          : 'text-[#24A0ED]'
                      }`}
                    >
                      {formatKobo(tx.signedDisplayKobo, { showPlus: true })}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3 text-xs text-slate-500">
          <span>
            Showing {rows.length} of {total} activity entries
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={safePage <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="flex h-7 w-7 items-center justify-center rounded-full border border-[#E4E4E4] disabled:opacity-40"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
            </button>
            {pageWindow(safePage, totalPages).map((p) => (
              <button
                key={p}
                type="button"
                onClick={() => setPage(p)}
                className={`flex h-7 w-7 items-center justify-center rounded-full text-xs font-medium ${
                  p === safePage ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-100'
                }`}
              >
                {p}
              </button>
            ))}
            <button
              type="button"
              disabled={safePage >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              className="flex h-7 w-7 items-center justify-center rounded-full border border-[#E4E4E4] disabled:opacity-40"
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      <ReceiptModal open={!!selectedTx} onClose={() => setSelectedTx(null)} transaction={selectedTx} />
    </main>
  );
};

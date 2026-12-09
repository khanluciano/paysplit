import React, { useState } from 'react';
import { ChevronDown, ChevronRight, Copy, Target } from 'lucide-react';
import { useParams } from 'react-router-dom';
import { formatKobo } from '../lib/money';
import { AdminExecution, AdminRule, AdminTransaction, AdminUserDetail, AdminWallet, getAdminUser } from './adminClient';
import {
  AdminHeader, Avatar, Empty, ErrorMessage, Loading, Pill, SearchBox, Segmented, Shell, StatCard, Table, TablePanel, Tag,
  formatDateShort, formatDateTime, kycLabel, ordinal,
} from './adminUi';
import { useAdminData } from './useAdminData';

type Tab = 'transactions' | 'split' | 'wallets' | 'beneficiary' | 'profile';
const TABS: { value: Tab; label: string }[] = [
  { value: 'transactions', label: 'Transactions' },
  { value: 'split', label: 'Split' },
  { value: 'wallets', label: 'Wallets' },
  { value: 'beneficiary', label: 'Beneficiary' },
  { value: 'profile', label: 'Profile & Verification' },
];

const WALLET_KINDS = ['WALLET_SPLIT', 'WALLET_TO_SALARY'];
const WALLET_TONE: Record<AdminWallet['color'], { card: string; icon: string }> = {
  green: { card: 'from-[#E9FAEE] to-white', icon: 'bg-emerald-600' },
  red: { card: 'from-[#FFEFEA] to-white', icon: 'bg-orange-600' },
  purple: { card: 'from-[#F1EAFE] to-white', icon: 'bg-purple-600' },
  blue: { card: 'from-[#E6F3FE] to-white', icon: 'bg-sky-500' },
  amber: { card: 'from-[#FFF6E0] to-white', icon: 'bg-amber-500' },
};

function amountTone(t: AdminTransaction): string {
  if (t.signedDisplayKobo > 0 && !WALLET_KINDS.includes(t.kind)) return 'text-emerald-600';
  return t.kind === 'BENEFICIARY_PAYOUT' ? 'text-red-600' : 'text-[#24A0ED]';
}

const ActivityTable: React.FC<{ rows: AdminTransaction[]; title: string; filters: { value: string; label: string }[]; match: (t: AdminTransaction, f: string) => boolean }> = ({
  rows, title, filters, match,
}) => {
  const [q, setQ] = useState('');
  const [f, setF] = useState(filters[0].value);
  const shown = rows.filter(
    (t) => match(t, f) && `${t.reference} ${t.destinationLabel}`.toLowerCase().includes(q.trim().toLowerCase()),
  );
  return (
    <TablePanel
      title={title}
      controls={
        <>
          <SearchBox label={`Search ${title}`} value={q} onChange={setQ} />
          <Segmented label={`${title} filter`} value={f} onChange={setF} options={filters} />
        </>
      }
      footer={<span>Showing {shown.length} of {rows.length} activity entries</span>}
    >
      {shown.length === 0 ? (
        <Empty message="No transactions available." />
      ) : (
        <Table head={['Reference', 'Destination', 'Category', 'Date', 'Status', 'Amount', '']} className="min-w-[860px]">
          {shown.map((t) => (
            <tr key={t.id}>
              <td className="px-4 py-4">{t.reference}</td>
              <td className="px-4 py-4">{t.destinationLabel || t.note || t.kind.replace(/_/g, ' ')}</td>
              <td className="px-4 py-4">{t.category ? <Tag>{t.category}</Tag> : '—'}</td>
              <td className="px-4 py-4">{formatDateTime(t.createdAt)}</td>
              <td className="px-4 py-4"><Pill value={t.status} /></td>
              <td className={`px-4 py-4 ${amountTone(t)}`}>{formatKobo(t.amountKobo, { showPlus: t.signedDisplayKobo > 0 })}</td>
              <td className="px-4 py-4"><ChevronRight className="h-4 w-4 text-slate-700" /></td>
            </tr>
          ))}
        </Table>
      )}
    </TablePanel>
  );
};

const method = (r: AdminRule) => (r.ruleType === 'FIXED_KOBO' ? formatKobo(r.value) : `${r.value}%`);
const RUN_LABEL: Record<AdminExecution['triggerType'], string> = { AUTOMATIC: 'Automatic', MANUAL: 'Run Now', ADMIN_TEST: 'Admin test' };

const SplitTab: React.FC<{ rules: AdminRule[]; executions: AdminExecution[] }> = ({ rules, executions }) => {
  const [q, setQ] = useState('');
  const [status, setStatus] = useState<'all' | 'ACTIVE' | 'PAUSED'>('all');
  const [openRun, setOpenRun] = useState<string | null>(null);
  const shown = rules.filter(
    (r) => (status === 'all' || r.status === status) && `${r.name} ${r.destinationLabel}`.toLowerCase().includes(q.trim().toLowerCase()),
  );
  return (
    <div className="space-y-4">
      <TablePanel
        title="All Split Rules"
        controls={
          <>
            <SearchBox label="Search split rules" value={q} onChange={setQ} />
            <Segmented label="Rule status" value={status} onChange={setStatus}
              options={[{ value: 'all', label: 'All' }, { value: 'ACTIVE', label: 'Active' }, { value: 'PAUSED', label: 'Paused' }]} />
          </>
        }
        footer={<span>Showing {shown.length} of {rules.length} activity entries</span>}
      >
        {shown.length === 0 ? (
          <Empty message={rules.length === 0 ? 'No split rules created.' : 'No rules match your search.'} />
        ) : (
          <Table head={['Rule Name', 'Destination', 'Method', 'Date Created', 'Allocated This Month', 'Status']} className="min-w-[860px]">
            {shown.map((r) => (
              <tr key={r.id}>
                <td className="px-4 py-4"><p>{r.name}</p><p className="text-xs text-slate-500">Priority {r.priority}</p></td>
                <td className="px-4 py-4">{r.destinationLabel} <span className="text-xs text-slate-500">({r.destinationType === 'WALLET' ? 'wallet' : 'beneficiary'})</span></td>
                <td className="px-4 py-4">{method(r)}</td>
                <td className="px-4 py-4">{formatDateTime(r.createdAt)}</td>
                <td className="px-4 py-4 font-medium">{formatKobo(r.allocatedThisMonthKobo)}</td>
                <td className="px-4 py-4"><Pill value={r.status === 'ACTIVE' ? 'Active' : r.status === 'DRAFT' ? 'Draft' : 'Paused'} /></td>
              </tr>
            ))}
          </Table>
        )}
      </TablePanel>

      <TablePanel title="Split history" footer={<span>Showing {executions.length} most recent runs</span>}>
        {executions.length === 0 ? (
          <Empty message="No split runs yet." />
        ) : (
          <Table head={['', 'Date', 'Type', 'Salary', 'Wallets', 'Beneficiaries', 'Left', 'Status']} className="min-w-[900px]">
            {executions.flatMap((run) => {
              const open = openRun === run.id;
              return [
                <tr key={run.id} className="cursor-pointer hover:bg-slate-50" onClick={() => setOpenRun(open ? null : run.id)}>
                  <td className="px-4 py-4">
                    <button type="button" aria-expanded={open} aria-label={`${open ? 'Hide' : 'Show'} breakdown`} className="text-slate-600"
                      onClick={(e) => { e.stopPropagation(); setOpenRun(open ? null : run.id); }}>
                      {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
                    </button>
                  </td>
                  <td className="px-4 py-4">{formatDateTime(run.createdAt)}</td>
                  <td className="px-4 py-4">{RUN_LABEL[run.triggerType]}</td>
                  <td className="px-4 py-4">{formatKobo(run.salaryAmountKobo)}</td>
                  <td className="px-4 py-4">{formatKobo(run.totalWalletsKobo)}</td>
                  <td className="px-4 py-4">{formatKobo(run.totalBeneficiariesKobo)}</td>
                  <td className="px-4 py-4">{formatKobo(run.remainingKobo)}</td>
                  <td className="px-4 py-4"><Pill value={run.status} /></td>
                </tr>,
                ...(open
                  ? [(
                    <tr key={`${run.id}-detail`}>
                      <td colSpan={8} className="bg-[#FAFAFA] px-4 py-3">
                        <table className="w-full text-xs">
                          <thead><tr className="text-slate-500">
                            <th className="py-1.5 text-left font-normal">#</th><th className="text-left font-normal">Rule → destination</th>
                            <th className="text-left font-normal">Requested</th><th className="text-left font-normal">Moved</th><th className="text-left font-normal">Status</th>
                          </tr></thead>
                          <tbody className="divide-y divide-[#E4E4E4]">
                            {run.items.map((i) => (
                              <tr key={`${i.ruleId}-${i.priority}-${i.ruleName}`}>
                                <td className="py-2">{i.priority}</td>
                                <td>{i.ruleName} <span className="text-slate-500">→ {i.destinationLabel}</span></td>
                                <td>{formatKobo(i.requestedKobo)}</td>
                                <td className="font-medium">{formatKobo(i.actualKobo)}</td>
                                <td><Pill value={i.status} />{i.reason && <span className="ml-2 text-slate-500">{i.reason}{i.availableKobo !== null ? ` (${formatKobo(i.availableKobo)} available)` : ''}</span>}
                                  {i.status === 'Pending' && <span className="ml-2 text-slate-500">held for bank transfer</span>}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </td>
                    </tr>
                  )]
                  : []),
              ];
            })}
          </Table>
        )}
      </TablePanel>
    </div>
  );
};

const Detail: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div className="py-2">
    <p className="text-sm text-slate-500">{label}</p>
    <p className="mt-1 text-base text-slate-900">{children}</p>
  </div>
);

const ProfileTab: React.FC<{ d: AdminUserDetail }> = ({ d }) => {
  const [copied, setCopied] = useState(false);
  const account = d.salaryAccount?.accountNumber;
  const copy = async () => {
    if (!account) return;
    try {
      await navigator.clipboard.writeText(account);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard unavailable */
    }
  };
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
      <div className="rounded-3xl border border-[#E4E4E4] bg-[#F9F9F9] p-4">
        <h2 className="mb-3 px-1 text-lg">Account Details</h2>
        <div className="rounded-2xl border border-[#E4E4E4] bg-white p-4">
          <div className="flex items-start justify-between">
            <p className="text-sm text-slate-500">Account Number:</p>
            <button type="button" onClick={copy} aria-label="Copy account number" className="text-slate-900">
              {copied ? <span className="text-xs text-emerald-600">Copied</span> : <Copy className="h-5 w-5" />}
            </button>
          </div>
          <p className="mt-1 break-all text-3xl font-semibold tracking-tight">{account ?? 'Not provisioned'}</p>
          <Detail label="Account Name:">{d.user.fullName}</Detail>
          <Detail label="Bank Name:">{d.user.bankName}</Detail>
        </div>
        <h2 className="mb-3 mt-5 px-1 text-lg">Other Details</h2>
        <div className="rounded-2xl border border-[#E4E4E4] bg-white p-4">
          <Detail label="Salary Amount">{formatKobo(d.user.monthlySalaryKobo)}</Detail>
          <Detail label="Phone Number:">{d.phone || '—'}</Detail>
          <Detail label="Government ID / BVN / NIN:">{d.kycLast4 ? `******${d.kycLast4}` : '—'}</Detail>
        </div>
      </div>
      <div className="self-start rounded-3xl border border-[#E4E4E4] bg-[#F9F9F9] p-4">
        <h2 className="mb-3 px-1 text-lg">KYC Verification Checklist:</h2>
        <div className="rounded-2xl border border-[#E4E4E4] bg-white p-4">
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="text-base">Identity &amp; Liveness{d.kycIdType ? ` (${d.kycIdType})` : ''}</p>
              <p className="mt-1 text-sm text-slate-500">
                {d.kycSubmittedAt ? `Submitted: ${formatDateShort(d.kycSubmittedAt)}` : 'Not submitted'}
              </p>
            </div>
            <Pill value={d.user.kycStatus === 'APPROVED' ? 'Approved' : kycLabel(d.user.kycStatus)} />
          </div>
          {d.kycReason && <p className="mt-3 text-sm text-red-600">{d.kycReason}</p>}
          <p className="mt-3 text-right text-sm text-slate-500">by: Didit verification provider</p>
        </div>
      </div>
    </div>
  );
};

export const AdminUserDetailPage: React.FC = () => {
  const { id = '' } = useParams();
  const [tab, setTab] = useState<Tab>('transactions');
  const { data: d, error, loading } = useAdminData(() => getAdminUser(id), [id]);

  if (loading) return <Loading />;
  if (error || !d) return <ErrorMessage message={error ?? 'User not found'} />;

  const cumulative = d.wallets.reduce((sum, w) => sum + w.balanceKobo, 0);
  const categories = new Set(d.beneficiaries.map((b) => b.category)).size;
  const verified = d.user.kycStatus === 'APPROVED';

  return (
    <>
      <AdminHeader title="Users" crumbs={[{ label: 'Dashboard', to: '/admin' }, { label: 'Manage Users', to: '/admin/users' }, { label: d.user.fullName }]} />

      <section className="flex flex-wrap items-center gap-5 rounded-3xl bg-[#F6F6F6] p-6 sm:p-8">
        <Avatar name={d.user.fullName} size={84} />
        <div>
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="text-3xl font-medium text-slate-900">{d.user.fullName}</h2>
            <Pill value={verified ? 'Verified' : kycLabel(d.user.kycStatus)} />
          </div>
          <p className="mt-2 flex flex-wrap items-baseline gap-x-5 gap-y-1 text-slate-900">
            <span className="text-xl">{d.user.email}</span>
            <span className="text-sm">Country: {d.country === 'NG' ? 'Nigeria' : d.country}</span>
            <span className="text-sm">Joined: {d.user.createdAt.slice(0, 10)}</span>
          </p>
        </div>
      </section>

      <div className="mt-5 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard title="Active Wallet" value={d.wallets.length} sub={`Cumulative balance: NGN ${(cumulative / 100).toLocaleString('en-NG', { minimumFractionDigits: 2 })}`} />
        <StatCard title="Saved Beneficiaries" value={d.beneficiaries.length} sub={`Across ${categories} categories`} />
        <StatCard title="Active Split Rule" value={d.rules.filter((r) => r.status === 'ACTIVE').length} sub={d.rules.length > 0 ? `${d.rules.length} rule${d.rules.length === 1 ? '' : 's'} in total` : undefined} />
        <StatCard title="Expected Salary Date" value={`${ordinal(d.user.expectedPaydayDay)} of month`} />
      </div>

      <div role="tablist" aria-label="User sections" className="mt-6 inline-flex max-w-full gap-1 overflow-x-auto rounded-2xl bg-[#F3F3F3] p-1.5">
        {TABS.map((t) => (
          <button
            key={t.value}
            role="tab"
            type="button"
            aria-selected={tab === t.value}
            onClick={() => setTab(t.value)}
            className={`shrink-0 rounded-xl px-4 py-2 text-sm ${tab === t.value ? 'bg-[#E6E6E6] font-medium text-slate-900' : 'text-slate-500 hover:text-slate-800'}`}
          >
            {t.label}
          </button>
        ))}
      </div>

      <Shell className="mt-4">
        {tab === 'transactions' && (
          <ActivityTable
            rows={d.activity}
            title="Financial Activity"
            filters={[{ value: 'all', label: 'All' }, { value: 'wallet', label: 'Wallet' }, { value: 'beneficiary', label: 'Beneficiary' }]}
            match={(t, f) => f === 'all' || (f === 'wallet' ? WALLET_KINDS.includes(t.kind) : t.kind === 'BENEFICIARY_PAYOUT')}
          />
        )}

        {tab === 'split' && <SplitTab rules={d.rules} executions={d.executions} />}

        {tab === 'wallets' && (
          <>
            {d.wallets.length === 0 ? (
              <Empty message="No wallets created." />
            ) : (
              <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
                {d.wallets.map((w) => {
                  const pct = w.targetKobo ? Math.min(100, Math.round((w.balanceKobo / w.targetKobo) * 100)) : null;
                  const tone = WALLET_TONE[w.color] ?? WALLET_TONE.green;
                  return (
                    <article key={w.id} className={`rounded-3xl bg-gradient-to-b p-5 ${tone.card}`}>
                      <div className="flex items-center justify-between gap-3">
                        <div className="flex items-center gap-3">
                          <span className={`flex h-12 w-12 items-center justify-center rounded-xl text-white ${tone.icon}`}><Target className="h-6 w-6" /></span>
                          <div>
                            <p className="text-lg font-medium text-slate-900">{w.name}</p>
                            <p className="text-sm text-slate-500">{w.category}</p>
                          </div>
                        </div>
                        <p className="text-2xl font-medium">{formatKobo(w.balanceKobo)}</p>
                      </div>
                      {pct !== null && w.targetKobo && (
                        <div className="mt-6">
                          <div className="flex justify-between text-sm"><span>Target: {formatKobo(w.targetKobo)}</span><span className="font-semibold">{pct}%</span></div>
                          <div role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label={`${w.name} target progress`} className="mt-2 h-3 rounded-full bg-[#ECECEC]">
                            <div className="h-3 rounded-full bg-slate-900" style={{ width: `${pct}%` }} />
                          </div>
                        </div>
                      )}
                      <p className="mt-5 border-t border-dashed border-slate-300 pt-3 text-center text-sm text-slate-500">Created: {formatDateShort(w.createdAt)}</p>
                    </article>
                  );
                })}
              </div>
            )}
            <div className="mt-4">
              <ActivityTable
                rows={d.activity.filter((t) => WALLET_KINDS.includes(t.kind))}
                title="All Wallet Activity"
                filters={[{ value: 'all', label: 'All' }, { value: 'in', label: 'Money in' }, { value: 'out', label: 'Money out' }]}
                match={(t, f) => f === 'all' || (f === 'in' ? t.kind === 'WALLET_SPLIT' : t.kind === 'WALLET_TO_SALARY')}
              />
            </div>
          </>
        )}

        {tab === 'beneficiary' && (
          <TablePanel title="All Beneficiary" footer={<span>Showing {d.beneficiaries.length} of {d.beneficiaries.length} activity entries</span>}>
            {d.beneficiaries.length === 0 ? (
              <Empty message="No beneficiaries saved." />
            ) : (
              <Table head={['Recipient / Entity', 'Bank Name', 'Account Number', 'Category', 'Status', 'Date added']} className="min-w-[760px]">
                {d.beneficiaries.map((b) => (
                  <tr key={b.id}>
                    <td className="px-4 py-4">
                      <p>{b.name}</p>
                      {b.accountName && <p className="text-xs text-slate-500">{b.accountName}</p>}
                    </td>
                    <td className="px-4 py-4">{b.bankName}</td>
                    <td className="px-4 py-4">{b.accountNumber}</td>
                    <td className="px-4 py-4"><Tag>{b.category}</Tag></td>
                    <td className="px-4 py-4"><Pill value={b.status === 'ACTIVE' ? 'Active' : 'Paused'} /></td>
                    <td className="px-4 py-4">{formatDateShort(b.createdAt)}</td>
                  </tr>
                ))}
              </Table>
            )}
          </TablePanel>
        )}

        {tab === 'profile' && <ProfileTab d={d} />}
      </Shell>
    </>
  );
};

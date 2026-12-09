import React, { useState } from 'react';
import { Eye } from 'lucide-react';
import { Link } from 'react-router-dom';
import { formatKobo } from '../lib/money';
import { getAdminStats, listAdminUsers } from './adminClient';
import {
  AdminHeader, Empty, ErrorMessage, Loading, PersonCell, Pager, SearchBox, Segmented, Shell, StatCard, Table, TablePanel,
  formatDateTime, kycLabel, kycTone, ordinal,
} from './adminUi';
import { PayInModal } from './PayInModal';
import { useAdminData } from './useAdminData';

type Filter = 'ALL' | 'VERIFIED' | 'UNVERIFIED';
const COUNTRIES: Record<string, string> = { NG: 'Nigeria', GH: 'Ghana', KE: 'Kenya', ZA: 'South Africa', US: 'United States', GB: 'United Kingdom' };

export const AdminUsersPage: React.FC = () => {
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<Filter>('ALL');
  const [page, setPage] = useState(1);
  const [payInUserId, setPayInUserId] = useState<string | null>(null);
  const [refresh, setRefresh] = useState(0);
  const stats = useAdminData(getAdminStats, []);
  const { data, error, loading } = useAdminData(
    () => listAdminUsers({ search: search.trim(), kyc: filter === 'VERIFIED' ? 'APPROVED' : undefined, verified: filter === 'UNVERIFIED' ? 'false' : undefined, page }),
    [search, filter, page, refresh],
  );
  const s = stats.data;
  const rate = s && s.totalUsers ? Math.round((s.verifiedUsers / s.totalUsers) * 100) : 0;

  return (
    <>
      <AdminHeader title="Users" crumbs={[{ label: 'Dashboard', to: '/admin' }, { label: 'Manage Users' }]} />
      {s && (
        <div className="grid gap-4 md:grid-cols-3">
          <StatCard title="Total Users" value={s.totalUsers.toLocaleString('en-NG')} sub="Enrolled Employees" />
          <StatCard title="Verified Users" value={s.verifiedUsers.toLocaleString('en-NG')} sub={`${rate}% verification rate`} />
          <StatCard title="Pending Verification" value={s.pendingVerificationUsers.toLocaleString('en-NG')} sub="Pending compliance ID review" />
        </div>
      )}
      <Shell className="mt-8">
        <TablePanel
          title="All Employee"
          controls={
            <>
              <SearchBox label="Search users" value={search} onChange={(v) => { setSearch(v); setPage(1); }} />
              <Segmented label="Verification filter" value={filter} onChange={(v) => { setFilter(v); setPage(1); }}
                options={[{ value: 'ALL', label: 'All' }, { value: 'VERIFIED', label: 'Verified' }, { value: 'UNVERIFIED', label: 'Unverified' }]} />
            </>
          }
          footer={
            data ? (
              <>
                <span>Showing {data.items.length} of {data.total.toLocaleString('en-NG')} activity entries</span>
                <Pager page={data.page} pageSize={data.pageSize} total={data.total} onPage={setPage} />
              </>
            ) : undefined
          }
        >
          {loading && <Loading />}
          {error && <ErrorMessage message={error} />}
          {data && data.items.length === 0 && <Empty message="No users match your search." />}
          {data && data.items.length > 0 && (
            <Table head={['Employee', 'Country', 'Date Joined', 'KYC Verification', 'Salary Account', 'Total Amount paid', 'Pay date', 'Salary Amount', 'Action']} className="min-w-[1100px]">
              {data.items.map((u) => (
                <tr key={u.id}>
                  <td className="px-4 py-4"><PersonCell name={u.fullName} email={u.email} to={`/admin/users/${u.id}`} /></td>
                  <td className="px-4 py-4">{COUNTRIES[u.country] ?? u.country}</td>
                  <td className="px-4 py-4">{formatDateTime(u.createdAt)}</td>
                  <td className="px-4 py-4">
                    <p className={kycTone(u.kycStatus)}>{kycLabel(u.kycStatus)}</p>
                    <p className="text-xs text-slate-500">{u.kycIdType ? `${u.kycIdType} + Biometrics ID` : 'Not submitted'}</p>
                  </td>
                  <td className="px-4 py-4">
                    <p>{u.bankName}</p>
                    <p className="text-xs text-slate-500">{u.maskedAccountNumber ? `${u.maskedAccountNumber} NGN` : 'Not provisioned'}</p>
                  </td>
                  <td className="px-4 py-4">{formatKobo(u.totalPaidKobo)}</td>
                  <td className="px-4 py-4">{ordinal(u.expectedPaydayDay)}</td>
                  <td className="px-4 py-4">{formatKobo(u.monthlySalaryKobo)}</td>
                  <td className="px-4 py-4">
                    <div className="flex items-center justify-end gap-3">
                      {u.payInEligible ? (
                        <button type="button" onClick={() => setPayInUserId(u.id)}
                          className="rounded-lg bg-[#2AA3F0] px-4 py-1.5 text-sm font-medium text-white hover:bg-[#1B8CD4]">
                          Pay salary
                        </button>
                      ) : (
                        <span className="text-xs text-slate-500" title={u.payInIneligibleReason ?? ''}>{u.payInIneligibleReason}</span>
                      )}
                      <Link to={`/admin/users/${u.id}`} aria-label={`View ${u.fullName}`}><Eye className="h-5 w-5" /></Link>
                    </div>
                  </td>
                </tr>
              ))}
            </Table>
          )}
        </TablePanel>
      </Shell>
      <PayInModal userId={payInUserId} onClose={() => setPayInUserId(null)} onDone={() => setRefresh((n) => n + 1)} />
    </>
  );
};

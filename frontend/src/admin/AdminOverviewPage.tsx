import React, { useState } from 'react';
import { Eye } from 'lucide-react';
import { Link } from 'react-router-dom';
import { formatKobo } from '../lib/money';
import { getAdminProfile, getAdminStats, listAdminTransactions, listAdminUsers } from './adminClient';
import {
  Empty, ErrorMessage, Loading, PersonCell, Pill, SearchBox, Shell, StatCard, Table, TablePanel, formatDateShort, kycLabel, kycTone,
} from './adminUi';
import { ReconciliationCard } from './ReconciliationCard';
import { useAdminData } from './useAdminData';

function greeting(): string {
  const h = new Date().getHours();
  return h < 12 ? 'Good Morning' : h < 17 ? 'Good Afternoon' : 'Good Evening';
}

const ViewAll: React.FC<{ to: string; children: React.ReactNode }> = ({ to, children }) => (
  <Link to={to} className="text-[#24A0ED] hover:underline">{children} &gt;</Link>
);

export const AdminOverviewPage: React.FC = () => {
  const profile = useAdminData(getAdminProfile, []);
  const stats = useAdminData(getAdminStats, []);
  const [userQ, setUserQ] = useState('');
  const [payQ, setPayQ] = useState('');
  const users = useAdminData(() => listAdminUsers({ search: userQ.trim() }), [userQ]);
  const pays = useAdminData(() => listAdminTransactions({ search: payQ.trim() }), [payQ]);
  const s = stats.data;
  const today = new Date().toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' });
  const [weekday, ...rest] = today.split(', ');
  const rate = s && s.totalUsers ? Math.round((s.verifiedUsers / s.totalUsers) * 100) : 0;

  return (
    <>
      <h1 className="text-4xl font-medium text-slate-900">
        {greeting()}, {profile.data?.firstName ?? 'Admin'}!
      </h1>
      <p className="mb-8 mt-3 text-lg text-slate-600">
        <span className="font-medium text-slate-900">{weekday},</span> {rest.join(', ')}
      </p>

      {stats.error && <ErrorMessage message={stats.error} />}
      {stats.loading && <Loading />}
      {s && (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <StatCard title="Total Users" value={s.totalUsers.toLocaleString('en-NG')} sub="Enrolled Employees" to="/admin/users" link={{ label: 'Browse/view all', to: '/admin/users' }} />
          <StatCard title="Verified Users" value={s.verifiedUsers.toLocaleString('en-NG')} sub={`${rate}% verification rate`} to="/admin/users" />
          <StatCard title="Pending Verification" value={s.pendingVerificationUsers.toLocaleString('en-NG')} sub="Pending compliance ID review" to="/admin/users" />
          <StatCard title="Total Salary Paid" value={formatKobo(s.totalSalaryPaidKobo)} sub={`disbursed to ${s.usersPaidCount} employee${s.usersPaidCount === 1 ? '' : 's'}`} to="/admin/transactions" />
        </div>
      )}

      <Shell className="mt-8">
        <div className="grid gap-4 xl:grid-cols-2">
          <TablePanel
            title="Recent Users"
            controls={<SearchBox label="Search recent users" value={userQ} onChange={setUserQ} />}
            footer={
              <>
                <span>Showing {users.data?.items.length ?? 0} of {users.data?.total ?? 0} activity entries</span>
                <ViewAll to="/admin/users">View Full List</ViewAll>
              </>
            }
          >
            {users.loading && <Loading />}
            {users.error && <ErrorMessage message={users.error} />}
            {users.data && users.data.items.length === 0 && <Empty message="No users yet." />}
            {users.data && users.data.items.length > 0 && (
              <Table head={['Employee', 'Joined', 'Verification', 'Status', 'Action']} className="min-w-[560px]">
                {users.data.items.map((u) => (
                  <tr key={u.id}>
                    <td className="px-4 py-4"><PersonCell name={u.fullName} email={u.email} to={`/admin/users/${u.id}`} /></td>
                    <td className="px-4 py-4">{formatDateShort(u.createdAt)}</td>
                    <td className={`px-4 py-4 ${kycTone(u.kycStatus)}`}>{kycLabel(u.kycStatus)}</td>
                    <td className="px-4 py-4"><Pill value="Active" /></td>
                    <td className="px-4 py-4">
                      <Link to={`/admin/users/${u.id}`} aria-label={`View ${u.fullName}`}><Eye className="h-5 w-5" /></Link>
                    </td>
                  </tr>
                ))}
              </Table>
            )}
          </TablePanel>

          <TablePanel
            title="Recent Salary payment"
            controls={<SearchBox label="Search salary payments" value={payQ} onChange={setPayQ} />}
            footer={
              <>
                <span>Showing {pays.data?.items.length ?? 0} of {pays.data?.total ?? 0} activity entries</span>
                <ViewAll to="/admin/transactions">View Full Ledger</ViewAll>
              </>
            }
          >
            {pays.loading && <Loading />}
            {pays.error && <ErrorMessage message={pays.error} />}
            {pays.data && pays.data.items.length === 0 && <Empty message="No salary received yet." />}
            {pays.data && pays.data.items.length > 0 && (
              <Table head={['Employee', 'Pay ID', 'Status', 'Amount']} className="min-w-[560px]">
                {pays.data.items.map((t) => (
                  <tr key={t.id}>
                    <td className="px-4 py-4"><PersonCell name={t.userName} email={t.userEmail} to={`/admin/users/${t.userId}`} /></td>
                    <td className="px-4 py-4">{t.reference}</td>
                    <td className="px-4 py-4"><Pill value={t.status === 'Success' ? 'Completed' : t.status} /></td>
                    <td className="px-4 py-4 text-[#24A0ED]">{formatKobo(t.amountKobo)}</td>
                  </tr>
                ))}
              </Table>
            )}
          </TablePanel>
        </div>
      </Shell>
      <ReconciliationCard />
    </>
  );
};

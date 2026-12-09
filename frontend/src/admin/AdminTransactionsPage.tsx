import React, { useState } from 'react';
import { formatKobo } from '../lib/money';
import { listAdminTransactions } from './adminClient';
import {
  AdminHeader, Empty, ErrorMessage, Loading, PersonCell, Pager, Pill, SearchBox, Shell, Table, TablePanel, formatDateTime, inputClass,
} from './adminUi';
import { useAdminData } from './useAdminData';

const STATUSES = ['Success', 'Pending', 'Failed', 'Retrying', 'Reversed'];

export const AdminTransactionsPage: React.FC = () => {
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [page, setPage] = useState(1);
  const { data, error, loading } = useAdminData(
    () => listAdminTransactions({ search: search.trim(), status, from, to, page }),
    [search, status, from, to, page],
  );
  const reset = <T,>(set: (v: T) => void) => (v: T) => { set(v); setPage(1); };

  return (
    <>
      <AdminHeader title="Salary Ledger" crumbs={[{ label: 'Dashboard', to: '/admin' }, { label: 'Salary Ledger' }]} />
      <Shell>
        <TablePanel
          title="All Salary Payments"
          controls={
            <>
              <SearchBox label="Search transactions" value={search} onChange={reset(setSearch)} />
              <select aria-label="Filter by status" value={status} onChange={(e) => reset(setStatus)(e.target.value)} className={`${inputClass} !w-auto !py-2`}>
                <option value="">All statuses</option>
                {STATUSES.map((s) => <option key={s}>{s}</option>)}
              </select>
              <input aria-label="From date" type="date" value={from} onChange={(e) => reset(setFrom)(e.target.value)} className={`${inputClass} !w-auto !py-2`} />
              <input aria-label="To date" type="date" value={to} onChange={(e) => reset(setTo)(e.target.value)} className={`${inputClass} !w-auto !py-2`} />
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
          {data && data.items.length === 0 && <Empty message="No salary transactions yet." />}
          {data && data.items.length > 0 && (
            <Table head={['Employee', 'Pay ID', 'Provider reference', 'Date', 'Status', 'Amount']} className="min-w-[820px]">
              {data.items.map((t) => (
                <tr key={t.id}>
                  <td className="px-4 py-4"><PersonCell name={t.userName} email={t.userEmail} to={`/admin/users/${t.userId}`} /></td>
                  <td className="px-4 py-4">{t.reference}</td>
                  <td className="px-4 py-4 text-slate-500">{t.providerReference ?? '—'}</td>
                  <td className="px-4 py-4">{formatDateTime(t.createdAt)}</td>
                  <td className="px-4 py-4"><Pill value={t.status === 'Success' ? 'Completed' : t.status} /></td>
                  <td className="px-4 py-4 text-[#24A0ED]">{formatKobo(t.amountKobo)}</td>
                </tr>
              ))}
            </Table>
          )}
        </TablePanel>
      </Shell>
    </>
  );
};

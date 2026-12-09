import React, { useState } from 'react';
import { formatKobo } from '../lib/money';
import { getAdminPayIn, listAdminPayIns } from './adminClient';
import { RunBreakdown } from './RunBreakdown';
import { AdminHeader, Empty, ErrorMessage, Loading, Pager, Pill, Shell, Table, TablePanel, formatDateTime } from './adminUi';
import { useAdminData } from './useAdminData';

/** History of admin-initiated test pay-ins; open one to see its split outcome (FR-32). */
export const AdminRunsPage: React.FC = () => {
  const [page, setPage] = useState(1);
  const [openId, setOpenId] = useState<string | null>(null);
  const runs = useAdminData(() => listAdminPayIns({ page }), [page]);
  const detail = useAdminData(() => (openId ? getAdminPayIn(openId) : Promise.resolve(null)), [openId]);

  return (
    <>
      <AdminHeader title="Test Runs" crumbs={[{ label: 'Dashboard', to: '/admin' }, { label: 'Test Runs' }]} />
      <Shell>
        <TablePanel
          title="Admin-initiated runs"
          footer={runs.data ? <><span>{runs.data.total} run{runs.data.total === 1 ? '' : 's'}</span><Pager page={runs.data.page} pageSize={runs.data.pageSize} total={runs.data.total} onPage={setPage} /></> : undefined}
        >
          {runs.loading && <Loading />}
          {runs.error && <ErrorMessage message={runs.error} />}
          {runs.data && runs.data.items.length === 0 && <Empty message="No admin test runs yet. Start one from Manage Users → Pay salary." />}
          {runs.data && runs.data.items.length > 0 && (
            <Table head={['When', 'User', 'By', 'Amount', 'Split result', 'Status', '']} className="min-w-[860px]">
              {runs.data.items.map((r) => (
                <tr key={r.id} className={openId === r.id ? 'bg-[#F4F9FF]' : ''}>
                  <td className="px-4 py-4">{formatDateTime(r.createdAt)}</td>
                  <td className="px-4 py-4">{r.userName}</td>
                  <td className="px-4 py-4">{r.adminName}</td>
                  <td className="px-4 py-4">{formatKobo(r.amountKobo)}</td>
                  <td className="px-4 py-4">{r.splitResult ?? '—'}</td>
                  <td className="px-4 py-4"><Pill value={r.status === 'CONFIRMED' ? 'Completed' : 'Pending'} /></td>
                  <td className="px-4 py-4 text-right">
                    <button type="button" onClick={() => setOpenId(openId === r.id ? null : r.id)} className="text-[#24A0ED] hover:underline">
                      {openId === r.id ? 'Hide' : 'View'}
                    </button>
                  </td>
                </tr>
              ))}
            </Table>
          )}
        </TablePanel>
        {openId && (
          <div className="mt-6 rounded-3xl border border-[#E4E4E4] bg-white p-5">
            {detail.loading && <Loading />}
            {detail.error && <ErrorMessage message={detail.error} />}
            {detail.data && (
              <>
                <h2 className="mb-1 text-lg text-slate-900">Run for {detail.data.userName}</h2>
                <p className="mb-4 text-xs text-slate-500">Reference {detail.data.reference} · {detail.data.environment} test activity</p>
                {detail.data.execution ? <RunBreakdown execution={detail.data.execution} /> : <p className="text-sm text-slate-600">{detail.data.splitResult ?? 'No split ran.'}</p>}
              </>
            )}
          </div>
        )}
      </Shell>
    </>
  );
};

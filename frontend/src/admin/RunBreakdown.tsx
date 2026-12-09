import React from 'react';
import { formatKobo } from '../lib/money';
import type { AdminExecution } from './adminClient';
import { Pill, Table } from './adminUi';

/** Per-rule outcome of one split run: requested vs allocated, status, skip reason, and what stayed in the account. */
export const RunBreakdown: React.FC<{ execution: AdminExecution }> = ({ execution: e }) => (
  <div>
    <div className="mb-3 flex flex-wrap items-center gap-x-6 gap-y-1 text-sm">
      <span>Salary split: <strong>{formatKobo(e.salaryAmountKobo)}</strong></span>
      <span>To wallets: {formatKobo(e.totalWalletsKobo)}</span>
      <span>To beneficiaries: {formatKobo(e.totalBeneficiariesKobo)}</span>
      <span>Remaining: <strong>{formatKobo(e.remainingKobo)}</strong></span>
      <Pill value={e.status} />
    </div>
    <div className="overflow-x-auto rounded-xl border border-[#E4E4E4] bg-white">
      <Table head={['#', 'Rule', 'Destination', 'Requested', 'Allocated', 'Status']} className="min-w-[640px]">
        {e.items.map((i) => (
          <tr key={`${i.ruleId}-${i.priority}`}>
            <td className="px-4 py-3">{i.priority}</td>
            <td className="px-4 py-3">{i.ruleName}</td>
            <td className="px-4 py-3">{i.destinationLabel}</td>
            <td className="px-4 py-3">{formatKobo(i.requestedKobo)}</td>
            <td className="px-4 py-3">{formatKobo(i.actualKobo)}</td>
            <td className="px-4 py-3">
              <Pill value={i.status} />
              {i.reason && <p className="mt-1 text-xs text-slate-500">{i.reason}{i.availableKobo != null ? ` (available ${formatKobo(i.availableKobo)})` : ''}</p>}
            </td>
          </tr>
        ))}
      </Table>
    </div>
  </div>
);

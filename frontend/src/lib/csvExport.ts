import { LedgerTransaction } from '../types/paysplit';
import { formatKobo } from './money';

export function exportTransactionsCsv(transactions: LedgerTransaction[], filename = 'paysplit-statement.csv'): void {
  const headers = ['Reference', 'Destination / Rule', 'Category', 'Kind', 'Date', 'Status', 'Amount (NGN)', 'Amount (Kobo)'];
  const escape = (val: string) => `"${val.replace(/"/g, '""')}"`;
  // Spreadsheet apps run cells that start with = + - @ as formulas: neutralise free text we did not generate.
  const safe = (val: string) => escape(/^[=+\-@\t\r]/.test(val) ? `'${val}` : val);

  const rows = transactions.map((tx) => [
    safe(tx.reference),
    safe(tx.destinationLabel),
    safe(tx.category),
    escape(tx.kind),
    escape(tx.dateIso),
    escape(tx.status),
    escape(formatKobo(tx.signedDisplayKobo, { showPlus: true, showZeroDecimals: true })),
    String(tx.signedDisplayKobo),
  ]);

  const csvContent = [headers.map(escape).join(','), ...rows.map((r) => r.join(','))].join('\n');
  const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.setAttribute('download', filename);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

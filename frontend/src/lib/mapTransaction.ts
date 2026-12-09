import { ServerTransaction } from '../api/client';
import { LedgerTransaction } from '../types/paysplit';

export function fromServerTransaction(t: ServerTransaction): LedgerTransaction {
  return {
    id: t.id,
    reference: t.reference,
    destinationLabel: t.destinationLabel,
    category: t.category,
    kind: t.kind,
    walletId: t.walletId ?? undefined,
    beneficiaryId: t.beneficiaryId ?? undefined,
    ruleId: t.ruleId ?? undefined,
    dateIso: t.dateIso,
    status: t.status,
    amountKobo: t.amountKobo,
    signedDisplayKobo: t.signedDisplayKobo,
    note: t.note,
  };
}

/** Up to 7 page numbers around the current one, so a long history never renders hundreds of buttons. */
export function pageWindow(current: number, total: number): number[] {
  const size = Math.min(7, total);
  const start = Math.max(1, Math.min(current - Math.floor(size / 2), total - size + 1));
  return Array.from({ length: size }, (_, i) => start + i);
}

/**
 * Next expected salary date for a day-of-month (1-31). A day that does not exist in a month (31 in April, 30 in
 * February) falls on that month's LAST day (PRD FR-08) instead of rolling over into the next month.
 */
export function nextExpectedPayday(day: number, from: Date = new Date()): Date {
  const wanted = Math.min(31, Math.max(1, Math.trunc(day) || 25));
  const inMonth = (year: number, month: number) => {
    const last = new Date(year, month + 1, 0).getDate();
    return new Date(year, month, Math.min(wanted, last));
  };
  const today = new Date(from.getFullYear(), from.getMonth(), from.getDate());
  const thisMonth = inMonth(from.getFullYear(), from.getMonth());
  if (thisMonth >= today) return thisMonth;
  return inMonth(from.getFullYear(), from.getMonth() + 1);
}

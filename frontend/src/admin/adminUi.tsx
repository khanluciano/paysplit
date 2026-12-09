import React from 'react';
import { AlertCircle, ChevronLeft, ChevronRight, Loader2, Search } from 'lucide-react';
import { Link } from 'react-router-dom';

/* ---------- formatting ---------- */
export function errorText(err: unknown): string {
  return err instanceof Error ? err.message : 'Something went wrong';
}

export function formatDateTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const date = d.toLocaleDateString('en-US', { month: 'short', day: '2-digit', year: 'numeric' });
  const time = d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }).replace(' ', '');
  return `${date} | ${time}`;
}

export function formatDateShort(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleDateString('en-US', { month: 'short', day: '2-digit', year: 'numeric' });
}

export function ordinal(n: number): string {
  const s = ['th', 'st', 'nd', 'rd'];
  const v = n % 100;
  return `${n}${s[(v - 20) % 10] || s[v] || s[0]}`;
}

export function initials(name: string): string {
  return (
    name
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((p) => p[0]?.toUpperCase())
      .join('') || 'A'
  );
}

export const kycLabel = (status: string) =>
  status === 'APPROVED' ? 'Verified' : status.replace(/_/g, ' ').toLowerCase().replace(/^\w/, (c) => c.toUpperCase());

export const kycTone = (status: string) =>
  status === 'APPROVED' ? 'text-emerald-600' : status === 'REJECTED' ? 'text-red-600' : 'text-amber-600';

/* ---------- primitives ---------- */
export const Avatar: React.FC<{ name: string; size?: number }> = ({ name, size = 36 }) => (
  <span
    style={{ width: size, height: size, fontSize: size * 0.38 }}
    className="inline-flex shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-[#24A0ED] to-[#0B5E99] font-semibold text-white"
  >
    {initials(name)}
  </span>
);

const PILL: Record<string, string> = {
  Success: 'bg-[#E8F5EA] text-emerald-700',
  Completed: 'bg-[#E8F5EA] text-emerald-700',
  Active: 'bg-[#E8F5EA] text-emerald-700',
  Approved: 'bg-[#E8F5EA] text-emerald-700',
  Verified: 'bg-[#E8F5EA] text-emerald-700',
  Pending: 'bg-amber-50 text-amber-700',
  Retrying: 'bg-amber-50 text-amber-700',
  Failed: 'bg-red-50 text-red-700',
  Reversed: 'bg-red-50 text-red-700',
};

export const Pill: React.FC<{ value: string }> = ({ value }) => (
  <span className={`inline-block rounded-full px-2.5 py-1 text-[11px] font-medium ${PILL[value] ?? 'bg-slate-100 text-slate-600'}`}>
    {value}
  </span>
);

export const Tag: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <span className="inline-block rounded-lg border border-[#E4E4E4] bg-white px-3 py-1 text-xs text-slate-800">
    {children}
  </span>
);

export const Loading: React.FC = () => (
  <div role="status" className="flex items-center gap-2 py-10 text-sm text-slate-500">
    <Loader2 className="h-4 w-4 animate-spin" /> Loading…
  </div>
);

export const ErrorMessage: React.FC<{ message: string }> = ({ message }) => (
  <div role="alert" className="flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">
    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" /> {message}
  </div>
);

export const Empty: React.FC<{ message: string }> = ({ message }) => (
  <p className="py-12 text-center text-sm text-slate-500">{message}</p>
);

export const inputClass =
  'w-full rounded-2xl border border-[#E4E4E4] bg-white px-4 py-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-[#24A0ED] focus:outline-none';

export const outlineButton =
  'rounded-2xl border border-[#24A0ED] bg-white px-5 py-2.5 text-sm font-medium text-[#24A0ED] hover:bg-[#F4F9FF] disabled:opacity-50';

/* ---------- page header ---------- */
export const AdminHeader: React.FC<{
  title: string;
  crumbs: { label: string; to?: string }[];
}> = ({ title, crumbs }) => (
  <div className="mb-6">
    <h1 className="text-2xl font-medium text-slate-900">{title}</h1>
    <nav aria-label="Breadcrumb" className="mt-2 flex items-center gap-2 text-sm">
      {crumbs.map((c, i) => (
        <React.Fragment key={c.label}>
          {i > 0 && <span className="text-slate-400">/</span>}
          {c.to ? (
            <Link to={c.to} className="text-[#24A0ED] hover:underline">
              {c.label}
            </Link>
          ) : (
            <span className="text-slate-500">{c.label}</span>
          )}
        </React.Fragment>
      ))}
    </nav>
  </div>
);

/* ---------- stat card (light-blue gradient) ---------- */
export const StatCard: React.FC<{
  title: string;
  value: React.ReactNode;
  sub?: React.ReactNode;
  to?: string;
  link?: { label: string; to: string };
}> = ({ title, value, sub, to, link }) => (
  <div className="rounded-3xl bg-gradient-to-b from-[#EAF5FF] to-[#FBFDFF] p-5">
    <div className="flex items-start justify-between">
      <p className="text-base text-slate-800">{title}</p>
      {to && (
        <Link to={to} aria-label={`Open ${title}`} className="text-slate-700 hover:text-[#24A0ED]">
          <ChevronRight className="h-5 w-5" />
        </Link>
      )}
    </div>
    <p className="mt-8 text-[32px] font-semibold leading-none tracking-tight text-slate-900">{value}</p>
    <div className="mt-3 flex items-center justify-between gap-2 text-sm text-slate-600">
      <span>{sub}</span>
      {link && (
        <Link to={link.to} className="text-[#24A0ED] underline">
          {link.label}
        </Link>
      )}
    </div>
  </div>
);

/* ---------- nested panels from the Figma (outer shell > grey panel > white table) ---------- */
export const Shell: React.FC<{ children: React.ReactNode; className?: string }> = ({ children, className = '' }) => (
  <section className={`rounded-[32px] border border-[#E4E4E4] bg-white p-3 sm:p-4 ${className}`}>{children}</section>
);

export const SearchBox: React.FC<{ value: string; onChange: (v: string) => void; label: string }> = ({
  value,
  onChange,
  label,
}) => (
  <label className="flex w-full items-center gap-2 rounded-2xl border border-[#E4E4E4] bg-white px-3 py-2 text-sm text-slate-500 sm:w-52">
    <Search className="h-4 w-4 shrink-0" />
    <input
      aria-label={label}
      placeholder="Search"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className="w-full bg-transparent text-slate-900 placeholder:text-slate-400 focus:outline-none"
    />
  </label>
);

export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
}: {
  options: { value: T; label: string }[];
  value: T;
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex rounded-2xl border border-[#E4E4E4] bg-white p-1">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
          className={`rounded-xl px-3 py-1.5 text-sm ${
            value === o.value ? 'bg-white font-medium text-slate-900 shadow-sm ring-1 ring-[#E4E4E4]' : 'text-slate-600'
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export const TablePanel: React.FC<{
  title: string;
  controls?: React.ReactNode;
  children: React.ReactNode;
  footer?: React.ReactNode;
}> = ({ title, controls, children, footer }) => (
  <div className="rounded-3xl border border-[#E4E4E4] bg-[#F9F9F9] p-3 sm:p-4">
    <div className="mb-3 flex flex-col gap-3 px-1 sm:flex-row sm:items-center sm:justify-between">
      <h2 className="text-lg text-slate-900">{title}</h2>
      {controls && <div className="flex flex-wrap items-center gap-2">{controls}</div>}
    </div>
    <div className="overflow-x-auto rounded-2xl border border-[#E4E4E4] bg-white">{children}</div>
    {footer && <div className="mt-3 flex flex-wrap items-center justify-between gap-3 px-1 text-sm text-slate-500">{footer}</div>}
  </div>
);

export const Table: React.FC<{ head: string[]; children: React.ReactNode; className?: string }> = ({
  head,
  children,
  className = 'min-w-[720px]',
}) => (
  <table className={`w-full text-left text-sm ${className}`}>
    <thead>
      <tr className="border-b border-[#E4E4E4] text-slate-500">
        {head.map((h) => (
          <th key={h} scope="col" className="px-4 py-4 font-normal">
            {h}
          </th>
        ))}
      </tr>
    </thead>
    <tbody className="divide-y divide-[#E4E4E4] text-slate-900">{children}</tbody>
  </table>
);

export const PersonCell: React.FC<{ name: string; email: string; to?: string }> = ({ name, email, to }) => (
  <div className="min-w-0">
    {to ? (
      <Link to={to} className="text-slate-900 hover:text-[#24A0ED]">
        {name}
      </Link>
    ) : (
      <p>{name}</p>
    )}
    <p className="truncate text-xs text-slate-500">{email}</p>
  </div>
);

export const Pager: React.FC<{ page: number; pageSize: number; total: number; onPage: (p: number) => void }> = ({
  page,
  pageSize,
  total,
  onPage,
}) => {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const nums: (number | '…')[] = [];
  for (let i = 1; i <= pages; i += 1) {
    if (i === 1 || i === pages || Math.abs(i - page) <= 1 || (page <= 3 && i <= 5)) nums.push(i);
    else if (nums[nums.length - 1] !== '…') nums.push('…');
  }
  return (
    <nav aria-label="Pagination" className="flex items-center gap-1">
      <button
        type="button"
        aria-label="Previous page"
        disabled={page <= 1}
        onClick={() => onPage(page - 1)}
        className="flex h-9 w-9 items-center justify-center rounded-full text-slate-400 disabled:opacity-40"
      >
        <ChevronLeft className="h-4 w-4" />
      </button>
      {nums.map((n, i) =>
        n === '…' ? (
          <span key={`e${i}`} className="px-2">…</span>
        ) : (
          <button
            key={n}
            type="button"
            aria-current={n === page ? 'page' : undefined}
            onClick={() => onPage(n)}
            className={`flex h-9 w-9 items-center justify-center rounded-full text-sm ${
              n === page ? 'bg-black font-medium text-white' : 'text-slate-700 hover:bg-slate-100'
            }`}
          >
            {n}
          </button>
        ),
      )}
      <button
        type="button"
        aria-label="Next page"
        disabled={page >= pages}
        onClick={() => onPage(page + 1)}
        className="flex h-9 w-9 items-center justify-center rounded-full bg-slate-100 text-slate-700 disabled:opacity-40"
      >
        <ChevronRight className="h-4 w-4" />
      </button>
    </nav>
  );
};

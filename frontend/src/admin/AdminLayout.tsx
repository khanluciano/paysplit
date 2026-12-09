import React from 'react';
import { Bell, Search } from 'lucide-react';
import { Link, NavLink, Navigate, Outlet } from 'react-router-dom';
import { getAdminProfile, getAdminToken } from './adminClient';
import { Avatar } from './adminUi';
import { useAdminData } from './useAdminData';

const TABS = [
  { to: '/admin', label: 'Overview', end: true },
  { to: '/admin/users', label: 'Manage Users', end: false },
  { to: '/admin/runs', label: 'Test Runs', end: false },
  { to: '/admin/settings', label: 'Settings', end: false },
];

export const Logo: React.FC = () => (
  <span className="inline-flex items-center gap-2.5 text-lg font-medium text-slate-900">
    <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true">
      <rect x="3" y="5" width="28" height="26" rx="8" fill="#2AA3F0" />
      <path d="M8 27 26 7" stroke="#fff" strokeWidth="3" strokeLinecap="round" />
    </svg>
    Paysplit
  </span>
);

const TopNav: React.FC = () => {
  const { data } = useAdminData(getAdminProfile, []);
  const name = data?.firstName || 'Admin';
  return (
    <header className="sticky top-0 z-20 border-b border-[#E4E4E4] bg-white">
      <div className="mx-auto flex max-w-[1440px] items-center justify-between gap-3 px-4 py-3 sm:px-8">
        <Link to="/admin" aria-label="Paysplit admin home">
          <Logo />
        </Link>
        <nav aria-label="Admin" className="hidden items-stretch gap-2 md:flex">
          {TABS.map((t) => (
            <NavLink
              key={t.to}
              to={t.to}
              end={t.end}
              className={({ isActive }) =>
                `-mb-3 border-b-[3px] px-4 py-5 text-base ${
                  isActive ? 'border-[#24A0ED] font-semibold text-slate-900' : 'border-transparent text-slate-700 hover:text-slate-900'
                }`
              }
            >
              {t.label}
            </NavLink>
          ))}
        </nav>
        <div className="flex items-center gap-2">
          <Link to="/admin/users" aria-label="Search users" className="flex h-11 w-11 items-center justify-center rounded-xl border border-[#E4E4E4] hover:bg-slate-50">
            <Search className="h-5 w-5" />
          </Link>
          <button type="button" aria-label="Notifications" className="flex h-11 w-11 items-center justify-center rounded-xl border border-[#E4E4E4] hover:bg-slate-50">
            <Bell className="h-5 w-5" />
          </button>
          <Link to="/admin/settings" className="flex h-11 items-center gap-2 rounded-xl border border-[#E4E4E4] pl-1.5 pr-4 hover:bg-slate-50">
            <Avatar name={data ? `${data.firstName} ${data.lastName}` : 'Admin'} size={32} />
            <span className="hidden text-base sm:inline">{name}</span>
          </Link>
        </div>
      </div>
      <nav aria-label="Admin" className="flex gap-1 overflow-x-auto border-t border-[#E4E4E4] px-4 md:hidden">
        {TABS.map((t) => (
          <NavLink
            key={t.to}
            to={t.to}
            end={t.end}
            className={({ isActive }) =>
              `shrink-0 border-b-[3px] px-3 py-3 text-sm ${isActive ? 'border-[#24A0ED] font-semibold' : 'border-transparent text-slate-600'}`
            }
          >
            {t.label}
          </NavLink>
        ))}
      </nav>
    </header>
  );
};

/** Admin shell. Without an admin token the visitor is sent to the admin sign-in. */
export const AdminLayout: React.FC = () => {
  if (!getAdminToken()) return <Navigate to="/admin/login" replace />;
  return (
    <div className="min-h-screen bg-[#FBFDFF]">
      <TopNav />
      <main className="mx-auto w-full max-w-[1440px] px-4 py-6 sm:px-8">
        <Outlet />
      </main>
    </div>
  );
};

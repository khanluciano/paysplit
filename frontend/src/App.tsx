import React, { useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { TopNavbar } from './components/layout/TopNavbar';
import { AccountDetailsModal } from './components/modals/AccountDetailsModal';
import { AppStateProvider, useAppState } from './context/AppStateContext';
import { AnalyticsPage } from './pages/AnalyticsPage';
import { AuthPage } from './pages/AuthPage';
import { BeneficiaryDetailPage } from './pages/BeneficiaryDetailPage';
import { DashboardPage } from './pages/DashboardPage';
import { DestinationsPage } from './pages/DestinationsPage';
import { KycOnboardingPage } from './pages/KycOnboardingPage';
import { ProfileSettingsPage } from './pages/ProfileSettingsPage';
import { SplitRulesPage } from './pages/SplitRulesPage';
import { TransactionsPage } from './pages/TransactionsPage';
import { WalletDetailPage } from './pages/WalletDetailPage';
import { LandingPage } from './landing/LandingPage';
import { AdminLayout } from './admin/AdminLayout';
import { AdminLoginPage } from './admin/AdminLoginPage';
import { AdminOverviewPage } from './admin/AdminOverviewPage';
import { AdminRunsPage } from './admin/AdminRunsPage';
import { AdminSettingsPage } from './admin/AdminSettingsPage';
import { AdminTransactionsPage } from './admin/AdminTransactionsPage';
import { AdminUserDetailPage } from './admin/AdminUserDetailPage';
import { AdminUsersPage } from './admin/AdminUsersPage';

const AppShell: React.FC = () => {
  const { state, backendUnavailable } = useAppState();
  const [accountDetailsOpen, setAccountDetailsOpen] = useState(false);

  if (!state.isAuthenticated) {
    return (
      <Routes>
        <Route path="/auth" element={<AuthPage />} />
        <Route path="*" element={<Navigate to="/auth" replace />} />
      </Routes>
    );
  }

  return (
    <div className="min-h-screen bg-[#FBFDFF]">
      <TopNavbar onOpenPayIn={() => setAccountDetailsOpen(true)} />
      {backendUnavailable && (
        <div role="alert" className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-center text-xs font-medium text-amber-900">
          We can't reach PaySplit right now, so the balances below may be out of date. We'll keep trying.
        </div>
      )}
      <Routes>
        <Route path="/auth" element={<Navigate to="/dashboard" replace />} />
        <Route
          path="/dashboard"
          element={<DashboardPage onOpenAccountDetails={() => setAccountDetailsOpen(true)} />}
        />
        <Route path="/kyc" element={<KycOnboardingPage />} />
        <Route path="/transactions" element={<TransactionsPage />} />
        <Route path="/destinations" element={<DestinationsPage />} />
        <Route path="/destinations/wallet/:id" element={<WalletDetailPage />} />
        <Route path="/destinations/beneficiary/:id" element={<BeneficiaryDetailPage />} />
        <Route
          path="/split-rules"
          element={<SplitRulesPage onOpenAccountDetails={() => setAccountDetailsOpen(true)} />}
        />
        <Route path="/analytics" element={<AnalyticsPage />} />
        <Route
          path="/profile"
          element={<ProfileSettingsPage onOpenAccountDetails={() => setAccountDetailsOpen(true)} />}
        />
        <Route path="*" element={<Navigate to="/dashboard" replace />} />
      </Routes>

      <AccountDetailsModal
        open={accountDetailsOpen}
        onClose={() => setAccountDetailsOpen(false)}
      />
    </div>
  );
};

export const App: React.FC = () => {
  return (
    <AppStateProvider>
      <BrowserRouter>
        <Routes>
          {/* Admin portal: separate from the customer app and its auth state */}
          <Route path="/admin/login" element={<AdminLoginPage />} />
          <Route path="/admin" element={<AdminLayout />}>
            <Route index element={<AdminOverviewPage />} />
            <Route path="users" element={<AdminUsersPage />} />
            <Route path="users/:id" element={<AdminUserDetailPage />} />
            <Route path="transactions" element={<AdminTransactionsPage />} />
            <Route path="runs" element={<AdminRunsPage />} />
            <Route path="settings" element={<AdminSettingsPage />} />
          </Route>
          <Route path="/" element={<LandingPage />} />
          <Route path="/*" element={<AppShell />} />
        </Routes>
      </BrowserRouter>
    </AppStateProvider>
  );
};

export default App;

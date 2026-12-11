import React, { useEffect, useRef, useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { PageHeader } from '../components/layout/PageHeader';
import { ChangePasswordModal } from '../components/modals/ChangePasswordModal';
import { TwoStepCard } from '../components/profile/TwoStepCard';
import { DataPrivacyCard } from '../components/profile/DataPrivacyCard';
import { WalletCompactRow } from '../components/WalletCardTile';
import { useAppState } from '../context/AppStateContext';
import { formatOrdinalDay, koboToNairaString, nairaToKobo } from '../lib/money';

interface ProfileSettingsPageProps {
  onOpenAccountDetails: () => void;
}

export const ProfileSettingsPage: React.FC<ProfileSettingsPageProps> = ({
  onOpenAccountDetails,
}) => {
  const { state, updateProfile, updateNotificationPrefs, logout } = useAppState();
  const navigate = useNavigate();

  const [firstName, setFirstName] = useState(state.user.firstName);
  const [lastName, setLastName] = useState(state.user.lastName);
  const [email, setEmail] = useState(state.user.email);
  const [phone, setPhone] = useState(state.user.phone);
  const [employerName, setEmployerName] = useState(state.user.employerName);
  const [salaryInput, setSalaryInput] = useState(
    state.user.monthlySalaryKobo > 0
      ? koboToNairaString(state.user.monthlySalaryKobo).replace(/,/g, '')
      : ''
  );
  const [payday, setPayday] = useState(state.user.expectedPaydayDay || 25);

  // The server data arrives after the page first renders (and again on refresh). Re-seed the form from it, but only
  // while the user has not started editing, so a refresh can never overwrite what they are typing (or save blanks).
  const serverValues = JSON.stringify([
    state.user.firstName, state.user.lastName, state.user.email, state.user.phone, state.user.employerName,
    state.user.monthlySalaryKobo, state.user.expectedPaydayDay,
  ]);
  const seededRef = useRef(serverValues);
  useEffect(() => {
    const formValues = JSON.stringify([
      firstName, lastName, email, phone, employerName,
      nairaToKobo(salaryInput), payday,
    ]);
    const wasPristine = formValues === seededRef.current || (!firstName && !lastName && !phone && !employerName && !salaryInput);
    seededRef.current = serverValues;
    if (!wasPristine) return;
    setFirstName(state.user.firstName);
    setLastName(state.user.lastName);
    setEmail(state.user.email);
    setPhone(state.user.phone);
    setEmployerName(state.user.employerName);
    setSalaryInput(state.user.monthlySalaryKobo > 0 ? koboToNairaString(state.user.monthlySalaryKobo).replace(/,/g, '') : '');
    setPayday(state.user.expectedPaydayDay || 25);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [serverValues]);
  const [salaryError, setSalaryError] = useState<string | null>(null);

  const [notifTab, setNotifTab] = useState<'push' | 'sms' | 'email'>('push');
  const [copiedId, setCopiedId] = useState(false);
  const [copiedAcct, setCopiedAcct] = useState(false);
  const [savedBanner, setSavedBanner] = useState(false);
  const [passwordModalOpen, setPasswordModalOpen] = useState(false);

  const copyText = async (val: string, kind: 'id' | 'acct') => {
    try {
      await navigator.clipboard.writeText(val);
    } catch {
      // ignore
    }
    if (kind === 'id') {
      setCopiedId(true);
      setTimeout(() => setCopiedId(false), 1500);
    } else {
      setCopiedAcct(true);
      setTimeout(() => setCopiedAcct(false), 1500);
    }
  };

  const handleSaveProfile = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedSalary = salaryInput.trim();
    if (trimmedSalary && (!/^\d+(\.\d{1,2})?$/.test(trimmedSalary) || nairaToKobo(trimmedSalary) <= 0)) {
      setSalaryError('Enter your salary as a plain amount in naira, for example 850000 or 850000.50');
      return;
    }
    setSalaryError(null);
    updateProfile({
      firstName,
      lastName,
      email,
      phone,
      employerName,
      monthlySalaryKobo: nairaToKobo(salaryInput),
      expectedPaydayDay: payday,
    });
    setSavedBanner(true);
    setTimeout(() => setSavedBanner(false), 2500);
  };

  const togglePref = (key: keyof typeof state.notificationPrefs.push) => {
    const current = state.notificationPrefs[notifTab];
    updateNotificationPrefs({
      ...state.notificationPrefs,
      [notifTab]: {
        ...current,
        [key]: !current[key],
      },
    });
  };

  const notifLabels: { key: keyof typeof state.notificationPrefs.push; label: string }[] = [
    { key: 'salaryReceived', label: 'Salary inflow received & confirmed in ledger' },
    { key: 'splitCompleted', label: 'Automated split run completed successfully' },
    { key: 'ruleSkipped', label: 'Rule skipped due to insufficient remaining salary' },
    { key: 'weeklySummary', label: 'Weekly savings & allocation progress digest' },
  ];

  const initials = `${state.user.firstName?.[0] ?? 'P'}${state.user.lastName?.[0] ?? 'C'}`.toUpperCase();

  return (
    <main className="mx-auto max-w-[1320px] px-4 py-6 sm:px-6">
      <PageHeader
        title="Profile & Setting"
        breadcrumbs={[{ label: 'Dashboard', to: '/dashboard' }, { label: 'Profile & Setting' }]}
      />

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Left Column matching Profile & Setting.svg */}
        <div className="space-y-5 lg:col-span-4">
          <div className="ice-card rounded-3xl p-5">
            <div className="flex items-center gap-3.5">
              <div className="flex h-14 w-14 items-center justify-center rounded-full bg-slate-900 text-lg font-bold text-white">
                {initials}
              </div>
              <div>
                <h2 className="text-lg font-bold text-slate-900">
                  {state.user.firstName} {state.user.lastName}
                </h2>
                <p className="text-xs text-slate-500">{state.user.tierLabel}</p>
              </div>
            </div>

            <div className="mt-5 space-y-2.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-slate-500">Account ID:</span>
                <button
                  type="button"
                  onClick={() => copyText(state.user.accountCode, 'id')}
                  className="inline-flex items-center gap-1.5 font-semibold text-slate-900"
                >
                  {state.user.accountCode}
                  {copiedId ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                </button>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-slate-500">Member since:</span>
                <span className="font-medium text-slate-900">{state.user.memberSince}</span>
              </div>
            </div>

            {state.user.kycStatus !== 'VERIFIED' && (
              <button
                type="button"
                onClick={() => navigate('/kyc')}
                className="mt-5 w-full rounded-xl bg-[#24A0ED] py-2.5 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
              >
                Complete KYC Verification
              </button>
            )}
          </div>

          {/* Account Details Card */}
          <div className="rounded-3xl border border-[#E4E4E4] bg-white p-5 shadow-card">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-slate-900">Account Details</h3>
              <button
                type="button"
                onClick={onOpenAccountDetails}
                className="text-xs font-semibold text-[#24A0ED] hover:underline"
              >
                Simulate Pay-In
              </button>
            </div>

            <div className="mt-3 rounded-2xl border border-[#E4E4E4] bg-[#FBFDFF] p-4">
              {state.user.dvaAccountNumber ? (
                <div className="flex items-start justify-between">
                  <div>
                    <p className="text-[11px] text-slate-500">Account Number:</p>
                    <p className="mt-0.5 text-2xl font-bold tracking-tight text-slate-900">
                      {state.user.dvaAccountNumber}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => copyText(state.user.dvaAccountNumber, 'acct')}
                    className="rounded-lg p-1.5 text-slate-600 hover:bg-slate-100"
                  >
                    {copiedAcct ? <Check className="h-4 w-4 text-emerald-600" /> : <Copy className="h-4 w-4" />}
                  </button>
                </div>
              ) : (
                <div>
                  <p className="text-[11px] text-slate-500">Account Number:</p>
                  <p className="mt-1 text-xs text-slate-600">
                    Your salary account isn&apos;t set up yet. It needs completed identity verification and a phone number on your profile.
                  </p>
                  <button
                    type="button"
                    onClick={onOpenAccountDetails}
                    className="mt-3 rounded-xl bg-[#24A0ED] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
                  >
                    Create my salary account
                  </button>
                </div>
              )}

              <p className="mt-3 text-[11px] text-slate-500">Account Name:</p>
              <p className="text-xs font-semibold text-slate-900">{state.user.dvaAccountName}</p>
              <p className="mt-2 text-[11px] text-slate-500">Bank Name:</p>
              <p className="text-xs font-semibold text-slate-900">{state.user.dvaBankName}</p>
            </div>

            <h3 className="mb-2.5 mt-5 text-sm font-semibold text-slate-900">Wallets</h3>
            <div className="space-y-2">
              {state.wallets.length === 0 ? (
                <p className="text-xs text-slate-500">No wallets created yet.</p>
              ) : (
                state.wallets.map((w) => (
                  <WalletCompactRow
                    key={w.id}
                    wallet={w}
                    onClick={() => navigate(`/destinations/wallet/${w.id}`)}
                  />
                ))
              )}
            </div>

            <h3 className="mb-2.5 mt-5 text-sm font-semibold text-slate-900">Here to help</h3>
            <div className="rounded-2xl border border-[#E4E4E4] bg-white p-4">
              <p className="text-xs leading-relaxed text-slate-500">
                Questions about your account? Our support team is available around the clock.
              </p>
              <a
                href="mailto:support@paysplit.app"
                className="mt-3 inline-block text-xs font-medium text-[#24A0ED] hover:underline"
              >
                Contact support →
              </a>
            </div>
          </div>
        </div>

        {/* Right Column */}
        <div className="space-y-5 lg:col-span-8">
          <form onSubmit={handleSaveProfile} className="rounded-3xl border border-[#E4E4E4] bg-white p-6 shadow-card space-y-6">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">Personal details</h3>
              <div className="mt-3.5 grid grid-cols-1 gap-3.5 sm:grid-cols-2">
                <div>
                  <label htmlFor="f-profilesettingspage-first-name-1" className="mb-1 block text-xs text-slate-600">First name</label>
                  <input id="f-profilesettingspage-first-name-1"
                    type="text"
                    value={firstName}
                    onChange={(e) => setFirstName(e.target.value)}
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>
                <div>
                  <label htmlFor="f-profilesettingspage-last-name-2" className="mb-1 block text-xs text-slate-600">Last name</label>
                  <input id="f-profilesettingspage-last-name-2"
                    type="text"
                    value={lastName}
                    onChange={(e) => setLastName(e.target.value)}
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>
                <div>
                  <label htmlFor="f-profilesettingspage-email-address-3" className="mb-1 block text-xs text-slate-600">Email address</label>
                  <input id="f-profilesettingspage-email-address-3"
                    type="email"
                    value={email}
                    readOnly
                    aria-describedby="profile-email-note"
                    title="Your sign-in email can't be changed here"
                    onChange={() => undefined}
                    className="w-full rounded-xl border border-[#E4E4E4] bg-slate-50 px-3 py-2.5 text-sm text-slate-500 focus:outline-none"
                  />
                  <p id="profile-email-note" className="mt-1 text-[11px] text-slate-400">Your sign-in email can't be changed here.</p>
                </div>
                <div>
                  <label htmlFor="f-profilesettingspage-phone-number-4" className="mb-1 block text-xs text-slate-600">Phone Number</label>
                  <input id="f-profilesettingspage-phone-number-4"
                    type="tel"
                    value={phone}
                    onChange={(e) => setPhone(e.target.value)}
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>
              </div>
            </div>

            <div className="border-t border-slate-100 pt-5">
              <h3 className="text-sm font-semibold text-slate-900">Salary Income Source</h3>
              <div className="mt-3.5 space-y-3.5">
                <div>
                  <label htmlFor="f-profilesettingspage-employer-5" className="mb-1 block text-xs text-slate-600">Employer</label>
                  <input id="f-profilesettingspage-employer-5"
                    type="text"
                    value={employerName}
                    onChange={(e) => setEmployerName(e.target.value)}
                    placeholder="e.g. Talent Nation"
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>
                <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
                  <div>
                    <label htmlFor="f-profilesettingspage-monthly-salary-amount-6" className="mb-1 block text-xs text-slate-600">Monthly Salary Amount (₦)</label>
                    <input id="f-profilesettingspage-monthly-salary-amount-6"
                      type="text"
                      value={salaryInput}
                      onChange={(e) => setSalaryInput(e.target.value)}
                      placeholder="850000"
                      inputMode="decimal"
                      aria-invalid={salaryError ? true : undefined}
                      className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                    />
                    {salaryError && <p role="alert" className="mt-1 text-[11px] text-red-600">{salaryError}</p>}
                  </div>
                  <div>
                    <label htmlFor="f-profilesettingspage-expected-salary-day-of-the-mon-7" className="mb-1 block text-xs text-slate-600">Expected salary day of the month (an estimate, not a confirmation)</label>
                    <select id="f-profilesettingspage-expected-salary-day-of-the-mon-7"
                      value={payday}
                      onChange={(e) => setPayday(Number(e.target.value))}
                      className="w-full rounded-xl border border-[#E4E4E4] bg-white px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                    >
                      {Array.from({ length: 31 }, (_, i) => i + 1).map((d) => (
                        <option key={d} value={d}>
                          {formatOrdinalDay(d)}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
              </div>
            </div>

            <div className="flex items-center justify-between pt-1">
              {savedBanner ? (
                <span className="text-xs font-medium text-emerald-600">Profile & salary baseline saved!</span>
              ) : (
                <span />
              )}
              <button
                type="submit"
                className="rounded-xl bg-[#24A0ED] px-5 py-2.5 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
              >
                Save Changes
              </button>
            </div>
          </form>

          {/* Notifications */}
          <div className="rounded-3xl border border-[#E4E4E4] bg-white p-6 shadow-card">
            <h3 className="text-sm font-semibold text-slate-900">Notifications</h3>

            <div className="mt-3 inline-flex rounded-xl border border-[#E4E4E4] bg-slate-50 p-1 text-xs">
              {(
                [
                  { id: 'push', label: 'Push Notifications' },
                  { id: 'sms', label: 'SMS Alerts' },
                  { id: 'email', label: 'Email Notifications' },
                ] as const
              ).map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setNotifTab(t.id)}
                  className={`rounded-lg px-3 py-1.5 font-medium transition ${
                    notifTab === t.id ? 'bg-[#EAF6FF] text-[#24A0ED] font-semibold' : 'text-slate-500'
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>

            <div className="mt-4 divide-y divide-slate-100">
              {notifLabels.map((item) => {
                const enabled = state.notificationPrefs[notifTab][item.key];
                return (
                  <div key={item.key} className="flex items-center justify-between py-3">
                    <span className="text-xs text-slate-700">{item.label}</span>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={enabled}
                      onClick={() => togglePref(item.key)}
                      className={`relative h-6 w-11 rounded-full transition ${
                        enabled ? 'bg-[#24A0ED]' : 'bg-slate-200'
                      }`}
                    >
                      <span
                        className={`block h-5 w-5 translate-y-0.5 rounded-full bg-white shadow transition ${
                          enabled ? 'translate-x-5' : 'translate-x-0.5'
                        }`}
                      />
                    </button>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Security */}
          <div className="rounded-3xl border border-[#E4E4E4] bg-white p-6 shadow-card">
            <h3 className="text-sm font-semibold text-slate-900">Security</h3>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#E4E4E4] p-4">
              <div>
                <p className="text-xs font-semibold text-slate-900">Password</p>
                <p className="text-[11px] text-slate-400">Last updated recently</p>
              </div>
              <button
                type="button"
                onClick={() => {
                  setPasswordModalOpen(true);
                }}
                className="rounded-xl border border-[#24A0ED] px-4 py-2 text-xs font-semibold text-[#24A0ED] hover:bg-[#F4F9FF]"
              >
                Change password
              </button>
            </div>
            <TwoStepCard />
          </div>

          <DataPrivacyCard onClosed={() => { logout(); navigate('/auth'); }} />
        </div>
      </div>

      <ChangePasswordModal open={passwordModalOpen} onClose={() => setPasswordModalOpen(false)} onChanged={() => { logout(); navigate('/auth'); }} />
    </main>
  );
};

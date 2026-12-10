import React, { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Circle, ExternalLink, RefreshCw, ShieldCheck } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import {
  ApiError,
  BackendKycStatus,
  getKycStatus,
  KycStatusResponse,
  startKycVerification,
  updateProfileApi,
} from '../api/client';
import { PageHeader } from '../components/layout/PageHeader';
import { useAppState } from '../context/AppStateContext';

const STATUS_LABELS: Record<BackendKycStatus, string> = {
  NOT_STARTED: 'Not started',
  IN_PROGRESS: 'In progress',
  PENDING_REVIEW: 'Pending review',
  ACTION_REQUIRED: 'Action required',
  APPROVED: 'Approved',
  REJECTED: 'Rejected',
  RE_VERIFICATION_REQUIRED: 'Re-verification required',
};

function isSupportedIdType(idType: string | null): idType is 'BVN' | 'NIN' {
  return idType === 'BVN' || idType === 'NIN';
}

export const KycOnboardingPage: React.FC = () => {
  const { state, updateProfile, refreshFromServer } = useAppState();
  const [phone, setPhone] = useState(state.user.phone ?? '');
  const hasPhone = Boolean((state.user.phone ?? '').trim());
  const navigate = useNavigate();

  const [kycStatus, setKycStatus] = useState<KycStatusResponse | null>(null);
  const [verificationUrl, setVerificationUrl] = useState<string | null>(null);
  const [loadingStatus, setLoadingStatus] = useState(true);
  const [startingVerification, setStartingVerification] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadStatus = useCallback(async (showLoading = false) => {
    if (showLoading) setLoadingStatus(true);
    try {
      const currentStatus = await getKycStatus();
      setKycStatus(currentStatus);
      if (currentStatus.status === 'APPROVED') setVerificationUrl(null);
      updateProfile({
        kycStatus: currentStatus.status === 'APPROVED' ? 'VERIFIED' : 'UNVERIFIED',
        tierLabel: currentStatus.tierLabel,
        kycIdType: isSupportedIdType(currentStatus.idType) ? currentStatus.idType : undefined,
        kycLast4: currentStatus.last4 ?? undefined,
      });
      setError(null);
    } catch (requestError) {
      setError(
        requestError instanceof ApiError
          ? requestError.message
          : requestError instanceof Error
            ? requestError.message
            : 'Could not load your verification status.'
      );
    } finally {
      if (showLoading) setLoadingStatus(false);
    }
  }, [updateProfile]);

  useEffect(() => {
    void loadStatus(true);
  }, [loadStatus]);

  useEffect(() => {
    if (!kycStatus || !['IN_PROGRESS', 'PENDING_REVIEW'].includes(kycStatus.status)) return;
    const intervalId = window.setInterval(() => void loadStatus(), 10_000);
    return () => window.clearInterval(intervalId);
  }, [kycStatus?.status, loadStatus]);

  const handleStartVerification = async () => {
    setError(null);
    setStartingVerification(true);
    try {
      if (!hasPhone) {
        if (!phone.trim()) throw new Error('Enter your phone number to continue.');
        // Saved first: it is needed to open your salary account once you are verified.
        await updateProfileApi({ phone: phone.trim() });
        await refreshFromServer();
      }
      const session = await startKycVerification();
      setVerificationUrl(session.verificationUrl);
      await loadStatus();
    } catch (requestError) {
      setError(
        requestError instanceof Error
          ? requestError.message
          : 'Could not start Didit verification. Please try again.'
      );
    } finally {
      setStartingVerification(false);
    }
  };

  const status = kycStatus?.status;
  const approved = status === 'APPROVED';
  const pendingReview = status === 'PENDING_REVIEW';
  const canStart = Boolean(kycStatus) && !approved && !pendingReview;
  const identityDone = approved || pendingReview;
  const steps = [
    { label: 'Profile Basics', done: true, current: false },
    { label: 'Identity Verification', done: identityDone, current: !identityDone },
    { label: 'Biometrics Liveness', done: approved, current: identityDone && !approved },
  ];

  return (
    <main className="mx-auto max-w-[1320px] px-4 py-6 sm:px-6">
      <PageHeader
        title="Identity verification"
        breadcrumbs={[{ label: 'Dashboard', to: '/dashboard' }, { label: 'Verification' }]}
      />

      <div className="grid gap-4 rounded-[32px] border border-[#E4E4E4] bg-white p-3 sm:p-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.6fr)]">
        <aside className="rounded-3xl bg-gradient-to-b from-[#EAF5FF] to-[#FBFDFF] p-6 sm:p-8" aria-label="Verification steps">
          <div className="mx-auto mb-8 flex h-20 w-16 items-center justify-center rounded-xl bg-white shadow-card text-[#24A0ED]">
            <ShieldCheck className="h-8 w-8" />
          </div>
          <ol className="space-y-5">
            {steps.map((step) => (
              <li key={step.label} className="flex flex-col items-center text-center">
                {step.done ? (
                  <CheckCircle2 className="h-6 w-6 text-[#24A0ED]" aria-hidden="true" />
                ) : (
                  <Circle className={`h-6 w-6 ${step.current ? 'text-[#24A0ED]' : 'text-slate-400'}`} aria-hidden="true" />
                )}
                <span
                  className={`mt-2 text-lg ${step.done || step.current ? 'text-[#24A0ED]' : 'text-slate-500'}`}
                  aria-current={step.current ? 'step' : undefined}
                >
                  {step.label}
                </span>
                <span className="sr-only">{step.done ? 'completed' : step.current ? 'current step' : 'upcoming'}</span>
              </li>
            ))}
          </ol>
          <p className="mt-8 text-center text-sm text-slate-800">
            We&apos;ll use your verification result to unlock salary splitting and transfers.
          </p>
        </aside>

        <div className="rounded-3xl border border-[#E4E4E4] bg-[#F9F9F9] p-3 sm:p-4">
        <section className="rounded-2xl border border-[#E4E4E4] bg-white p-6 sm:p-10">
        <div className="flex items-start gap-4">
          <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-[#F4F9FF] text-[#24A0ED]">
            {approved ? <CheckCircle2 className="h-6 w-6" /> : <ShieldCheck className="h-6 w-6" />}
          </div>
          <div className="min-w-0 flex-1">
            <h2 className="text-xl font-semibold text-slate-900">
              {approved ? 'Verification approved' : 'Verify with Didit'}
            </h2>
            <p className="mt-1 text-sm leading-relaxed text-slate-600">
              {approved
                ? 'Your identity has been verified. KYC-restricted financial actions are now unlocked.'
                : 'Didit will securely guide you through identity document checks and a liveness check. Your documents are submitted directly to Didit.'}
            </p>
          </div>
        </div>

        <div className="mt-6 rounded-2xl border border-slate-200 bg-slate-50 p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="text-xs font-medium uppercase tracking-wide text-slate-500">Current status</p>
              <p
                className={`mt-1 text-base font-semibold ${
                  approved ? 'text-emerald-700' : 'text-slate-900'
                }`}
                aria-live="polite"
              >
                {loadingStatus
                  ? 'Loading status…'
                  : kycStatus
                    ? STATUS_LABELS[kycStatus.status]
                    : 'Unavailable'}
              </p>
            </div>
            <button
              type="button"
              onClick={() => void loadStatus(true)}
              disabled={loadingStatus}
              className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loadingStatus ? 'animate-spin' : ''}`} />
              Refresh status
            </button>
          </div>
          {kycStatus?.tierLabel && (
            <p className="mt-2 text-xs text-slate-600">Account tier: {kycStatus.tierLabel}</p>
          )}
          {kycStatus?.nextStep && !approved && (
            <p className="mt-3 text-sm text-slate-700">{kycStatus.nextStep}</p>
          )}
          {kycStatus?.reason && (
            <p className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
              {kycStatus.reason}
            </p>
          )}
        </div>

        {error && (
          <div
            className="mt-5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700"
            role="alert"
          >
            {error}
          </div>
        )}

        {canStart && !hasPhone && (
          <div className="mt-5">
            <label htmlFor="kyc-phone" className="mb-1.5 block text-xs font-medium text-slate-700">
              Phone number *
            </label>
            <input
              id="kyc-phone"
              type="tel"
              inputMode="tel"
              autoComplete="tel"
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
              placeholder="08012345678"
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
            />
            <p className="mt-1 text-xs text-slate-500">Needed to open your salary account after verification.</p>
          </div>
        )}

        {verificationUrl && !approved && (
          <a
            href={verificationUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-5 inline-flex w-full items-center justify-center gap-2 rounded-xl border border-[#24A0ED] bg-[#F4F9FF] px-5 py-3 text-sm font-semibold text-[#1686CB] hover:bg-[#EAF5FF] sm:w-auto"
          >
            Continue to Didit
            <ExternalLink className="h-4 w-4" />
          </a>
        )}

        <div className="mt-6 flex flex-wrap gap-3">
          {canStart && (
            <button
              type="button"
              onClick={() => void handleStartVerification()}
              disabled={startingVerification || loadingStatus}
              className="inline-flex items-center justify-center rounded-xl bg-[#24A0ED] px-5 py-3 text-sm font-semibold text-white hover:bg-[#1B8CD4] disabled:cursor-not-allowed disabled:opacity-60"
            >
              {startingVerification
                ? 'Starting secure session…'
                : status === 'IN_PROGRESS'
                  ? 'Start a new Didit session'
                  : 'Start identity verification'}
            </button>
          )}
          {approved && (
            <button
              type="button"
              onClick={() => navigate('/split-rules')}
              className="rounded-xl bg-[#24A0ED] px-5 py-3 text-sm font-semibold text-white hover:bg-[#1B8CD4]"
            >
              Configure split rules
            </button>
          )}
          <button
            type="button"
            onClick={() => navigate('/dashboard')}
            className="rounded-xl border border-[#E4E4E4] bg-white px-5 py-3 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Return to dashboard
          </button>
        </div>
        </section>
        </div>
      </div>
    </main>
  );
};

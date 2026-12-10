import React, { useState } from 'react';
import { ArrowRight, MailCheck } from 'lucide-react';
import { forgotPasswordApi, resetPasswordApi } from '../../api/client';
import { PasswordInput } from '../ui/PasswordInput';

const inputClass = 'w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none';

/** Two steps: ask for a code, then set a new password with it. */
export const ForgotPasswordForm: React.FC<{ initialEmail: string; onBack: () => void; onDone: (message: string) => void }> = ({
  initialEmail,
  onBack,
  onDone,
}) => {
  const [step, setStep] = useState<'request' | 'reset'>('request');
  const [email, setEmail] = useState(initialEmail);
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  const request = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await forgotPasswordApi(email.trim());
      setInfo(res.message);
      setStep('reset');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not send a reset code');
    } finally {
      setBusy(false);
    }
  };

  const reset = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (password.length < 12) return setError('Password must be at least 12 characters.');
    if (password !== confirm) return setError('Password and Confirm Password must match.');
    setBusy(true);
    try {
      const res = await resetPasswordApi({ email: email.trim(), code: code.replace(/\D/g, ''), newPassword: password, confirmPassword: confirm });
      onDone(res.message);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not reset the password');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <h2 className="text-xl font-semibold text-slate-900">Reset your password</h2>
      <p className="mt-1 text-xs text-slate-500">
        {step === 'request' ? "Enter your account email and we'll send a 6-digit reset code." : `Enter the code sent to ${email} and choose a new password.`}
      </p>
      {info && (
        <div className="mt-4 flex items-start gap-2 rounded-xl border border-[#CBE6FC] bg-[#F4F9FF] px-3.5 py-2.5 text-xs text-slate-700" role="status">
          <MailCheck className="mt-0.5 h-4 w-4 shrink-0 text-[#24A0ED]" />
          <span>{info}</span>
        </div>
      )}
      {error && <div role="alert" className="mt-4 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">{error}</div>}

      {step === 'request' ? (
        <form onSubmit={request} className="mt-6 space-y-4">
          <div>
            <label htmlFor="fp-email" className="mb-1.5 block text-xs font-medium text-slate-700">Email Address *</label>
            <input id="fp-email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} className={inputClass} />
          </div>
          <button type="submit" disabled={busy} className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-[#24A0ED] py-3 text-sm font-semibold text-white hover:bg-[#1B8CD4] disabled:opacity-60">
            {busy ? 'Please wait...' : 'Send reset code'} <ArrowRight className="h-4 w-4" />
          </button>
        </form>
      ) : (
        <form onSubmit={reset} className="mt-6 space-y-4">
          <div>
            <label htmlFor="fp-code" className="mb-1.5 block text-xs font-medium text-slate-700">6-Digit Reset Code *</label>
            <input id="fp-code" inputMode="numeric" required maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
              className="w-full rounded-xl border border-[#E4E4E4] px-3.5 py-3 text-center text-lg font-bold tracking-[0.4em] focus:border-[#24A0ED] focus:outline-none" />
          </div>
          <div>
            <label htmlFor="fp-new" className="mb-1.5 block text-xs font-medium text-slate-700">New Password * <span className="text-slate-400">(min 12 chars)</span></label>
            <PasswordInput id="fp-new" required minLength={12} autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} className={inputClass} />
          </div>
          <div>
            <label htmlFor="fp-confirm" className="mb-1.5 block text-xs font-medium text-slate-700">Confirm New Password *</label>
            <PasswordInput id="fp-confirm" required minLength={12} autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} className={inputClass} />
          </div>
          <button type="submit" disabled={busy || code.length !== 6} className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-[#24A0ED] py-3 text-sm font-semibold text-white hover:bg-[#1B8CD4] disabled:opacity-60">
            {busy ? 'Please wait...' : 'Set new password'} <ArrowRight className="h-4 w-4" />
          </button>
          <button type="button" onClick={() => { setStep('request'); setError(null); }} className="w-full text-center text-xs font-medium text-[#24A0ED] hover:underline">
            Send a new code
          </button>
        </form>
      )}
      <button type="button" onClick={onBack} className="mt-4 text-xs font-medium text-slate-500 hover:text-slate-900">Back to Sign In</button>
    </div>
  );
};

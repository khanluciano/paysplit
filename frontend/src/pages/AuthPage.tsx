import React, { useState } from 'react';
import { ArrowRight, CheckCircle2, MailCheck, RotateCcw, ShieldCheck, Sparkles } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import { ApiError, MfaRequiredError, registerUser, resendVerification, SESSION_EXPIRED_KEY, verifyEmail } from '../api/client';
import { useAppState } from '../context/AppStateContext';
import { DEMO_ENABLED } from '../api/demoStore';
import { ForgotPasswordForm } from '../components/auth/ForgotPasswordForm';
import { PasswordInput } from '../components/ui/PasswordInput';

export const AuthPage: React.FC = () => {
  const { loginDemo, loginWithBackend, completeMfaLogin } = useAppState();
  const [challengeId, setChallengeId] = useState('');
  const [mfaCode, setMfaCode] = useState('');
  const navigate = useNavigate();

  const [mode, setMode] = useState<'login' | 'signup' | 'verify' | 'forgot' | 'mfa'>('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [firstName, setFirstName] = useState('');
  const [lastName, setLastName] = useState('');
  const [otpCode, setOtpCode] = useState('');
  const [loading, setLoading] = useState(false);
  const [resending, setResending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(() => {
    try {
      if (sessionStorage.getItem(SESSION_EXPIRED_KEY)) {
        sessionStorage.removeItem(SESSION_EXPIRED_KEY);
        return 'Your session expired. Please sign in again.';
      }
    } catch {
      /* storage unavailable */
    }
    return null;
  });

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setInfo(null);

    if (mode === 'login') {
      setLoading(true);
      try {
        await loginWithBackend({ email, password });
        navigate('/dashboard');
      } catch (err) {
        if (err instanceof MfaRequiredError) {
          setChallengeId(err.challengeId);
          setMfaCode('');
          setMode('mfa');
          setInfo(`We emailed a 6-digit code to ${email}. Enter it to finish signing in.`);
        } else if (err instanceof ApiError && err.status === 403) {
          setMode('verify');
          setInfo('Your email is not verified yet. Enter the 6-digit code from your email or resend a new one.');
        } else {
          setError(err instanceof Error ? err.message : 'Sign in failed');
        }
      } finally {
        setLoading(false);
      }
      return;
    }

    if (mode === 'signup') {
      if (password.length < 12) {
        setError('Password must be at least 12 characters.');
        return;
      }
      if (password !== confirmPassword) {
        setError('Password and Confirm Password must match.');
        return;
      }

      setLoading(true);
      try {
        const fullName = `${firstName.trim()} ${lastName.trim()}`.trim();
        const res = await registerUser({
          fullName,
          email: email.trim(),
          password,
          confirmPassword,
        });
        setOtpCode('');
        setInfo(res.message);
        setMode('verify');
      } catch (err) {
        if (err instanceof ApiError && err.status === 503) {
          // The account was saved but the email did not go out. Send them to the code step, where
          // "Resend Code" (or simply signing up again) sends a fresh one.
          setOtpCode('');
          setMode('verify');
          setInfo('We could not send the verification email just now. Tap "Resend Code" to try again.');
        } else {
          setError(err instanceof Error ? err.message : 'Registration failed');
        }
      } finally {
        setLoading(false);
      }
      return;
    }

    if (mode === 'mfa') {
      setLoading(true);
      try {
        await completeMfaLogin({ challengeId, code: mfaCode.replace(/\D/g, '') });
        navigate('/dashboard');
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Could not verify the code');
      } finally {
        setLoading(false);
      }
      return;
    }

    // mode === 'verify'
    const cleanedOtp = otpCode.replace(/\D/g, '');
    if (cleanedOtp.length !== 6) {
      setError('Please enter the 6-digit verification code sent to your email.');
      return;
    }

    setLoading(true);
    try {
      await verifyEmail({ email: email.trim(), code: cleanedOtp });
      if (password) {
        try {
          await loginWithBackend({ email: email.trim(), password });
          navigate('/dashboard');
          return;
        } catch (loginErr) {
          if (loginErr instanceof ApiError && loginErr.status === 403) {
            setError('Verification code was invalid or expired. Please check your email or resend a new code.');
            return;
          }
          throw loginErr;
        }
      }
      setInfo('Verification submitted. Please sign in with your email and password.');
      setMode('login');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Verification failed');
    } finally {
      setLoading(false);
    }
  };

  const handleResend = async () => {
    setError(null);
    setInfo(null);
    setResending(true);
    try {
      const res = await resendVerification({ email: email.trim() });
      setInfo(res.message);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not resend verification code');
    } finally {
      setResending(false);
    }
  };

  const handleLoadDemo = () => {
    loginDemo('paulclarke@gmail.com');
    navigate('/dashboard');
  };

  return (
    <div className="min-h-screen bg-[#FBFDFF] px-4 py-10 flex items-center justify-center">
      <div className="grid w-full max-w-4xl overflow-hidden rounded-3xl border border-[#E4E4E4] bg-white shadow-card lg:grid-cols-12">
        {/* Left Ice-Blue Brand & Value Prop Panel */}
        <div className="ice-card flex flex-col justify-between p-8 lg:col-span-5 border-b lg:border-b-0 lg:border-r border-[#E4E4E4]">
          <div>
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-[#24A0ED] text-white shadow-sm">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
                  <circle cx="12" cy="12" r="8.5" stroke="currentColor" strokeWidth="2.2" />
                  <path d="M7 17L17 7" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
                </svg>
              </div>
              <span className="text-lg font-semibold text-slate-900">Paysplit</span>
            </div>

            <h1 className="mt-8 text-2xl font-bold tracking-tight text-slate-900">
              Automate every naira on payday.
            </h1>
            <p className="mt-2.5 text-xs leading-relaxed text-slate-600">
              Route your salary into priority savings wallets and Nigerian bank beneficiaries with integer-kobo precision.
            </p>

            <div className="mt-6 space-y-3">
              {[
                'Priority-ordered fixed & percentage split rules',
                'Dedicated Providus / Paystack Virtual Account',
                'Verified identity & email-protected automated payouts',
              ].map((item) => (
                <div key={item} className="flex items-start gap-2 text-xs text-slate-700">
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#24A0ED]" />
                  <span>{item}</span>
                </div>
              ))}
            </div>
          </div>

          <div className="mt-8 rounded-2xl border border-[#CBE6FC] bg-white p-4">
            <div className="flex items-center gap-2 text-xs font-semibold text-slate-900">
              <ShieldCheck className="h-4 w-4 text-[#24A0ED]" />
              Double-Entry Ledger Protection
            </div>
            <p className="mt-1 text-[11px] text-slate-500">
              Every split executes atomically in kobo with full receipt & CSV audit trails.
            </p>
          </div>
        </div>

        {/* Right Form Panel */}
        <div className="p-8 lg:col-span-7">
          {mode === 'forgot' ? (
            <ForgotPasswordForm
              initialEmail={email}
              onBack={() => setMode('login')}
              onDone={(message) => {
                setPassword('');
                setError(null);
                setInfo(message);
                setMode('login');
              }}
            />
          ) : (
          <>
          {mode !== 'verify' && mode !== 'mfa' && (
            <div className="mb-6 inline-flex rounded-xl border border-[#E4E4E4] bg-slate-50 p-1">
              <button
                type="button"
                onClick={() => {
                  setMode('login');
                  setError(null);
                  setInfo(null);
                }}
                className={`rounded-lg px-4 py-1.5 text-xs font-semibold transition ${
                  mode === 'login' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
                }`}
              >
                Sign In
              </button>
              <button
                type="button"
                onClick={() => {
                  setMode('signup');
                  setError(null);
                  setInfo(null);
                }}
                className={`rounded-lg px-4 py-1.5 text-xs font-semibold transition ${
                  mode === 'signup' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
                }`}
              >
                Create Account
              </button>
            </div>
          )}

          <h2 className="text-xl font-semibold text-slate-900">
            {mode === 'login'
              ? 'Welcome back to Paysplit'
              : mode === 'signup'
              ? 'Create your Paysplit account'
              : mode === 'mfa'
              ? 'Two-step verification'
              : 'Verify your email address'}
          </h2>
          <p className="mt-1 text-xs text-slate-500">
            {mode === 'login'
              ? 'Sign in with your registered email and password.'
              : mode === 'signup'
              ? 'We will send a 6-digit verification code to your email via Brevo.'
              : mode === 'mfa'
              ? 'Enter the security code we emailed you.'
              : `Enter the 6-digit verification code sent to ${email}.`}
          </p>

          {info && (
            <div className="mt-4 flex items-start gap-2 rounded-xl border border-[#CBE6FC] bg-[#F4F9FF] px-3.5 py-2.5 text-xs text-slate-700">
              <MailCheck className="mt-0.5 h-4 w-4 shrink-0 text-[#24A0ED]" />
              <span>{info}</span>
            </div>
          )}

          {error && (
            <div className="mt-4 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit} className="mt-6 space-y-4">
            {mode === 'signup' && (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor="f-authpage-first-name-1" className="mb-1.5 block text-xs font-medium text-slate-700">First Name *</label>
                  <input id="f-authpage-first-name-1"
                    type="text"
                    required
                    value={firstName}
                    onChange={(e) => setFirstName(e.target.value)}
                    placeholder="Ada"
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>
                <div>
                  <label htmlFor="f-authpage-last-name-2" className="mb-1.5 block text-xs font-medium text-slate-700">Last Name *</label>
                  <input id="f-authpage-last-name-2"
                    type="text"
                    required
                    value={lastName}
                    onChange={(e) => setLastName(e.target.value)}
                    placeholder="Okafor"
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>
              </div>
            )}

            {mode === 'mfa' ? (
              <div>
                <label htmlFor="mfa-code" className="mb-1.5 block text-xs font-medium text-slate-700">6-Digit Security Code *</label>
                <input id="mfa-code" inputMode="numeric" required maxLength={6} value={mfaCode} onChange={(e) => setMfaCode(e.target.value.replace(/\D/g, ''))} placeholder="123456"
                  className="w-full rounded-xl border border-[#E4E4E4] px-3.5 py-3 text-center text-lg font-bold tracking-[0.4em] text-slate-900 focus:border-[#24A0ED] focus:outline-none" />
              </div>
            ) : mode !== 'verify' ? (
              <>
                <div>
                  <label htmlFor="f-authpage-email-address-3" className="mb-1.5 block text-xs font-medium text-slate-700">Email Address *</label>
                  <input id="f-authpage-email-address-3"
                    type="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@example.com"
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block text-xs font-medium text-slate-700">
                    Password * {mode === 'signup' && <span className="text-slate-400">(min 12 chars)</span>}
                  </label>
                  <PasswordInput
                    required
                    minLength={mode === 'signup' ? 12 : 1}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder={mode === 'signup' ? 'At least 12 characters' : 'Enter password'}
                    autoComplete={mode === 'signup' ? 'new-password' : 'current-password'}
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>

                {mode === 'login' && (
                  <div className="-mt-2 text-right">
                    <button
                      type="button"
                      onClick={() => {
                        setError(null);
                        setInfo(null);
                        setMode('forgot');
                      }}
                      className="text-xs font-medium text-[#24A0ED] hover:underline"
                    >
                      Forgot password?
                    </button>
                  </div>
                )}

                {mode === 'signup' && (
                  <div>
                    <label className="mb-1.5 block text-xs font-medium text-slate-700">Confirm Password *</label>
                    <PasswordInput
                      required
                      minLength={12}
                      autoComplete="new-password"
                      value={confirmPassword}
                      onChange={(e) => setConfirmPassword(e.target.value)}
                      placeholder="Re-enter password"
                      className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                    />
                  </div>
                )}
              </>
            ) : (
              <div>
                <label htmlFor="f-authpage-6-digit-verification-code-4" className="mb-1.5 block text-xs font-medium text-slate-700">6-Digit Verification Code *</label>
                <input id="f-authpage-6-digit-verification-code-4"
                  type="text"
                  required
                  maxLength={6}
                  value={otpCode}
                  onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, ''))}
                  placeholder="123456"
                  className="w-full rounded-xl border border-[#E4E4E4] px-3.5 py-3 text-center text-lg font-bold tracking-[0.4em] text-slate-900 focus:border-[#24A0ED] focus:outline-none"
                />
              </div>
            )}

            <button
              type="submit"
              disabled={loading}
              className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-[#24A0ED] py-3 text-sm font-semibold text-white hover:bg-[#1B8CD4] disabled:opacity-60"
            >
              {loading
                ? 'Please wait...'
                : mode === 'login'
                ? 'Sign In to Dashboard'
                : mode === 'signup'
                ? 'Create Account & Send Code'
                : mode === 'mfa'
                ? 'Verify & Sign In'
                : 'Verify Email & Sign In'}
              <ArrowRight className="h-4 w-4" />
            </button>
          </form>

          {mode === 'mfa' && (
            <button type="button" onClick={() => { setMode('login'); setError(null); setInfo(null); setPassword(''); }} className="mt-4 text-xs font-medium text-slate-500 hover:text-slate-900">
              Back to Sign In
            </button>
          )}

          {mode === 'verify' && (
            <div className="mt-4 flex items-center justify-between text-xs">
              <button
                type="button"
                disabled={resending}
                onClick={handleResend}
                className="inline-flex items-center gap-1.5 font-semibold text-[#24A0ED] hover:underline disabled:opacity-50"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                {resending ? 'Sending...' : 'Resend Code'}
              </button>
              <button
                type="button"
                onClick={() => {
                  setMode('login');
                  setError(null);
                  setInfo(null);
                }}
                className="font-medium text-slate-500 hover:text-slate-900"
              >
                Back to Sign In
              </button>
            </div>
          )}

          </>
          )}

          {DEMO_ENABLED && (
          <div className="mt-5 border-t border-slate-100 pt-5">
            <button
              type="button"
              onClick={handleLoadDemo}
              className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-[#E4E4E4] bg-[#F8FBFF] py-2.5 text-xs font-semibold text-slate-800 hover:border-[#24A0ED]"
            >
              <Sparkles className="h-3.5 w-3.5 text-[#24A0ED]" />
              Quick Launch Verified Demo (Paul Clarke — ₦850,000)
            </button>
          </div>
          )}
          <p className="mt-4 text-center text-[11px] text-slate-400">
            <Link to="/admin/login" className="hover:text-slate-700 hover:underline">
              Admin sign in
            </Link>
          </p>
        </div>
      </div>
    </div>
  );
};

import React, { useState } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import { adminForgotPassword, adminLogin, adminResetPassword, getAdminToken } from './adminClient';
import { Logo } from './AdminLayout';
import { PasswordInput } from '../components/ui/PasswordInput';
import { ErrorMessage, errorText, inputClass } from './adminUi';

type Mode = 'login' | 'request' | 'reset';

const Field: React.FC<{ id: string; label: string } & React.InputHTMLAttributes<HTMLInputElement>> = ({ id, label, ...rest }) => (
  <div>
    <label htmlFor={id} className="mb-2 block text-sm text-slate-900">{label}</label>
    {rest.type === 'password'
      ? <PasswordInput id={id} required className={inputClass} {...{ ...rest, type: undefined }} />
      : <input id={id} required className={inputClass} {...rest} />}
  </div>
);

export const AdminLoginPage: React.FC = () => {
  const navigate = useNavigate();
  const [mode, setMode] = useState<Mode>('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (getAdminToken()) return <Navigate to="/admin" replace />;

  const go = (next: Mode) => {
    setMode(next);
    setError(null);
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (mode === 'login') {
        await adminLogin(email.trim(), password);
        navigate('/admin', { replace: true });
      } else if (mode === 'request') {
        setInfo((await adminForgotPassword(email.trim())).message);
        go('reset');
      } else {
        if (password.length < 12) throw new Error('Password must be at least 12 characters.');
        if (password !== confirm) throw new Error('Password and Confirm Password must match.');
        setInfo((await adminResetPassword({ email: email.trim(), code, newPassword: password, confirmPassword: confirm })).message);
        setPassword('');
        setConfirm('');
        setCode('');
        go('login');
      }
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const title = mode === 'login' ? 'Admin sign in' : mode === 'request' ? 'Reset your password' : 'Choose a new password';
  const button = mode === 'login' ? 'Sign in' : mode === 'request' ? 'Send reset code' : 'Set new password';

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#FBFDFF] px-4">
      <form onSubmit={submit} className="w-full max-w-sm rounded-3xl border border-[#E4E4E4] bg-white p-7">
        <Logo />
        <h1 className="mt-6 text-2xl font-medium text-slate-900">{title}</h1>
        <p className="mt-1 text-xs text-slate-500">Authorized PaySplit administrators only.</p>
        {info && <p role="status" className="mt-4 rounded-xl border border-[#CBE6FC] bg-[#F4F9FF] p-3 text-xs text-slate-700">{info}</p>}
        <div className="mt-5 space-y-4">
          <Field id="admin-email" label="Email" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} />
          {mode === 'reset' && (
            <Field id="admin-code" label="6-digit reset code" inputMode="numeric" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} />
          )}
          {mode !== 'request' && (
            <Field id="admin-password" label={mode === 'reset' ? 'New password (min 12 characters)' : 'Password'} type="password" minLength={mode === 'reset' ? 12 : undefined}
              autoComplete={mode === 'reset' ? 'new-password' : 'current-password'} value={password} onChange={(e) => setPassword(e.target.value)} />
          )}
          {mode === 'reset' && (
            <Field id="admin-confirm" label="Confirm new password" type="password" minLength={12} autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
          )}
          {error && <ErrorMessage message={error} />}
          <button type="submit" disabled={busy} className="w-full rounded-2xl bg-[#2AA3F0] py-3 text-sm font-medium text-white hover:bg-[#1B8CD4] disabled:opacity-50">
            {busy ? 'Please wait…' : button}
          </button>
          <p className="text-center text-xs">
            {mode === 'login' ? (
              <button type="button" onClick={() => { setInfo(null); go('request'); }} className="text-[#24A0ED] hover:underline">Forgot your password?</button>
            ) : (
              <button type="button" onClick={() => go('login')} className="text-slate-500 hover:text-slate-900">Back to sign in</button>
            )}
          </p>
        </div>
      </form>
    </div>
  );
};

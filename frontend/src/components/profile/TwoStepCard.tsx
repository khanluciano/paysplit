import React, { useState } from 'react';
import { confirmMfaApi, disableMfaApi, getStoredAccessToken, startMfaApi } from '../../api/client';
import { useAppState } from '../../context/AppStateContext';
import { PasswordInput } from '../ui/PasswordInput';

/** Turn two-step verification (emailed sign-in code) on or off. */
export const TwoStepCard: React.FC = () => {
  const { state, updateProfile } = useAppState();
  const live = Boolean(getStoredAccessToken());
  const on = Boolean(state.user.mfaEnabled);
  const [challengeId, setChallengeId] = useState<string | null>(null);
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [disabling, setDisabling] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong');
    } finally {
      setBusy(false);
    }
  };

  const start = () =>
    run(async () => {
      setChallengeId((await startMfaApi()).challengeId);
      setInfo('We emailed a 6-digit code to your account email.');
    });

  const confirm = (e: React.FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await confirmMfaApi(challengeId ?? '', code);
      updateProfile({ mfaEnabled: true });
      setChallengeId(null);
      setCode('');
      setInfo('Two-step verification is on.');
    });
  };

  const disable = (e: React.FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await disableMfaApi(password);
      updateProfile({ mfaEnabled: false });
      setDisabling(false);
      setPassword('');
      setInfo('Two-step verification is off.');
    });
  };

  const input = 'rounded-xl border border-[#E4E4E4] px-3 py-2 text-sm focus:border-[#24A0ED] focus:outline-none';
  return (
    <div className="mt-3 rounded-2xl border border-[#E4E4E4] p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-xs font-semibold text-slate-900">Two-step verification {on && <span className="ml-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] text-emerald-700">On</span>}</p>
          <p className="text-[11px] text-slate-400">{live ? 'Ask for a code we email you each time you sign in.' : 'Available when signed in with a real account.'}</p>
        </div>
        {!challengeId && !disabling && (
          <button type="button" disabled={!live || busy} onClick={on ? () => setDisabling(true) : start}
            className="rounded-xl border border-[#24A0ED] px-4 py-2 text-xs font-semibold text-[#24A0ED] hover:bg-[#F4F9FF] disabled:opacity-50">
            {on ? 'Turn off' : busy ? 'Sending...' : 'Turn on'}
          </button>
        )}
      </div>
      {info && <p role="status" className="mt-2 text-xs text-emerald-700">{info}</p>}
      {error && <p role="alert" className="mt-2 text-xs text-rose-600">{error}</p>}
      {challengeId && (
        <form onSubmit={confirm} className="mt-3 flex flex-wrap items-end gap-2">
          <div>
            <label htmlFor="mfa-enable-code" className="mb-1 block text-xs font-medium text-slate-700">6-digit code</label>
            <input id="mfa-enable-code" inputMode="numeric" maxLength={6} required value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} className={`${input} w-32 text-center tracking-widest`} />
          </div>
          <button type="submit" disabled={busy || code.length !== 6} className="rounded-xl bg-[#24A0ED] px-4 py-2 text-xs font-semibold text-white disabled:opacity-60">Confirm</button>
          <button type="button" onClick={() => { setChallengeId(null); setCode(''); }} className="px-2 py-2 text-xs text-slate-500">Cancel</button>
        </form>
      )}
      {disabling && (
        <form onSubmit={disable} className="mt-3 flex flex-wrap items-end gap-2">
          <div>
            <label htmlFor="mfa-disable-pw" className="mb-1 block text-xs font-medium text-slate-700">Confirm with your password</label>
            <PasswordInput id="mfa-disable-pw" required autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} className={input} />
          </div>
          <button type="submit" disabled={busy} className="rounded-xl bg-rose-600 px-4 py-2 text-xs font-semibold text-white disabled:opacity-60">Turn off</button>
          <button type="button" onClick={() => { setDisabling(false); setPassword(''); }} className="px-2 py-2 text-xs text-slate-500">Cancel</button>
        </form>
      )}
    </div>
  );
};

import React, { useEffect, useState } from 'react';
import { Lock } from 'lucide-react';
import { changePasswordApi, getStoredAccessToken } from '../../api/client';
import { ModalShell } from './ModalShell';
import { PasswordInput } from '../ui/PasswordInput';

const inputClass = 'w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none';

export const ChangePasswordModal: React.FC<{ open: boolean; onClose: () => void; onChanged?: () => void }> = ({ open, onClose, onChanged }) => {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [changed, setChanged] = useState(false);

  useEffect(() => {
    if (open) {
      setCurrent('');
      setNext('');
      setConfirm('');
      setError(null);
      setDone(null);
      setChanged(false);
    }
  }, [open]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (next.length < 12) return setError('New password must be at least 12 characters.');
    if (next !== confirm) return setError('New password and confirmation must match.');
    if (!getStoredAccessToken()) {
      // The offline demo has no server account, so there is nothing real to change.
      return setDone('Demo mode: sign in with a real account to change a real password.');
    }
    setBusy(true);
    try {
      const res = await changePasswordApi({ currentPassword: current, newPassword: next });
      setDone(`${res.message} For your security every device was signed out: please sign in again.`);
      setChanged(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not change the password');
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell open={open} onClose={onClose} title="Change Password" subtitle="Update your PaySplit sign-in credentials" maxWidthClass="max-w-md">
      {done ? (
        <div className="py-4 text-center">
          <p className="text-sm font-semibold text-emerald-700" role="status">{done}</p>
          <button type="button" onClick={() => { onClose(); if (changed) onChanged?.(); }} className="mt-4 rounded-xl bg-[#24A0ED] px-5 py-2 text-xs font-semibold text-white">Done</button>
        </div>
      ) : (
        <form onSubmit={submit} className="space-y-3.5">
          {error && <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">{error}</div>}
          <div>
            <label htmlFor="cp-current" className="mb-1 block text-xs font-medium text-slate-700">Current Password</label>
            <div className="relative">
              <PasswordInput id="cp-current" required autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} className={inputClass} />
              <Lock className="absolute right-3 top-3 h-4 w-4 text-slate-400" />
            </div>
          </div>
          <div>
            <label htmlFor="cp-new" className="mb-1 block text-xs font-medium text-slate-700">New Password <span className="text-slate-400">(min 12 chars)</span></label>
            <PasswordInput id="cp-new" required minLength={12} autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} className={inputClass} />
          </div>
          <div>
            <label htmlFor="cp-confirm" className="mb-1 block text-xs font-medium text-slate-700">Confirm New Password</label>
            <PasswordInput id="cp-confirm" required minLength={12} autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} className={inputClass} />
          </div>
          <button type="submit" disabled={busy} className="w-full rounded-xl bg-[#24A0ED] py-2.5 text-sm font-semibold text-white hover:bg-[#1B8CD4] disabled:opacity-60">
            {busy ? 'Updating...' : 'Update Password'}
          </button>
        </form>
      )}
    </ModalShell>
  );
};

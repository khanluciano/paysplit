import React, { useState } from 'react';
import { closeAccountApi, exportMyDataApi, getStoredAccessToken } from '../../api/client';
import { saveBlob } from '../../lib/download';
import { PasswordInput } from '../ui/PasswordInput';

/** Data export and account closure (scope: data & privacy; PRD FR-25). Real sessions only. */
export const DataPrivacyCard: React.FC<{ onClosed: () => void }> = ({ onClosed }) => {
  const live = Boolean(getStoredAccessToken());
  const [busy, setBusy] = useState<'export' | 'close' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [password, setPassword] = useState('');

  const doExport = async () => {
    setBusy('export');
    setError(null);
    try {
      const { blob, filename } = await exportMyDataApi();
      saveBlob(blob, filename);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not export your data');
    } finally {
      setBusy(null);
    }
  };

  const doClose = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy('close');
    setError(null);
    try {
      await closeAccountApi(password);
      onClosed();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not close the account');
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="rounded-3xl border border-[#E4E4E4] bg-white p-6 shadow-card">
      <h3 className="text-sm font-semibold text-slate-900">Your data</h3>
      {!live && <p className="mt-2 text-[11px] text-slate-400">Available when signed in with a real account.</p>}
      {error && <div role="alert" className="mt-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">{error}</div>}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#E4E4E4] p-4">
        <div>
          <p className="text-xs font-semibold text-slate-900">Download my data</p>
          <p className="text-[11px] text-slate-400">Profile, wallets, rules, transactions and activity as a JSON file.</p>
        </div>
        <button type="button" disabled={!live || busy !== null} onClick={doExport}
          className="rounded-xl border border-[#24A0ED] px-4 py-2 text-xs font-semibold text-[#24A0ED] hover:bg-[#F4F9FF] disabled:opacity-50">
          {busy === 'export' ? 'Preparing...' : 'Export data'}
        </button>
      </div>
      <div className="mt-3 rounded-2xl border border-rose-100 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <p className="text-xs font-semibold text-slate-900">Close account</p>
            <p className="text-[11px] text-slate-400">Move all money out first. Your financial records are kept as required.</p>
          </div>
          {!confirming && (
            <button type="button" disabled={!live} onClick={() => setConfirming(true)}
              className="rounded-xl border border-rose-300 px-4 py-2 text-xs font-semibold text-rose-600 hover:bg-rose-50 disabled:opacity-50">
              Close account
            </button>
          )}
        </div>
        {confirming && (
          <form onSubmit={doClose} className="mt-3 flex flex-wrap items-end gap-2">
            <div className="min-w-[200px] flex-1">
              <label htmlFor="close-pw" className="mb-1 block text-xs font-medium text-slate-700">Confirm with your password</label>
              <PasswordInput id="close-pw" required autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)}
                className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2 text-sm focus:border-rose-400 focus:outline-none" />
            </div>
            <button type="submit" disabled={busy !== null} className="rounded-xl bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-60">
              {busy === 'close' ? 'Closing...' : 'Permanently close'}
            </button>
            <button type="button" onClick={() => { setConfirming(false); setPassword(''); }} className="px-2 py-2 text-xs text-slate-500">Cancel</button>
          </form>
        )}
      </div>
    </div>
  );
};

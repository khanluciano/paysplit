import React, { useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { WaitlistPlatform, joinWaitlist } from '../api/publicClient';

interface Props {
  platform: WaitlistPlatform | null;
  onClose: () => void;
}

const LABELS: Record<WaitlistPlatform, string> = { ios: 'the App Store', android: 'Google Play', web: 'PaySplit' };

export const NotifyModal: React.FC<Props> = ({ platform, onClose }) => {
  const [email, setEmail] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!platform) return undefined;
    setEmail('');
    setDone(null);
    setError(null);
    inputRef.current?.focus();
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [platform, onClose]);

  if (!platform) return null;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setDone(await joinWaitlist(email.trim(), platform));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="notify-title"
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-sm rounded-3xl border border-white/10 bg-[#0d0d0f] p-6 text-white"
      >
        <div className="flex items-start justify-between gap-3">
          <h2 id="notify-title" className="text-xl font-medium">
            Get notified for {LABELS[platform]}
          </h2>
          <button type="button" onClick={onClose} aria-label="Close" className="text-white/60 hover:text-white">
            <X className="h-5 w-5" />
          </button>
        </div>
        {done ? (
          <p role="status" className="mt-4 text-sm text-emerald-300">{done}</p>
        ) : (
          <form onSubmit={submit} className="mt-4 space-y-3">
            <p className="text-sm text-white/60">The mobile app isn&apos;t live yet. Leave your email and we&apos;ll tell you when it is.</p>
            <label className="block text-sm">
              <span className="sr-only">Email address</span>
              <input
                ref={inputRef}
                type="email"
                required
                autoComplete="email"
                placeholder="you@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full rounded-xl border border-white/15 bg-white/5 px-4 py-3 text-white placeholder:text-white/40 focus:border-[#2AA3F0] focus:outline-none"
              />
            </label>
            {error && <p role="alert" className="text-sm text-rose-300">{error}</p>}
            <button
              type="submit"
              disabled={busy}
              className="w-full rounded-xl bg-[#2AA3F0] py-3 text-sm font-semibold text-white hover:bg-[#1B8CD4] disabled:opacity-60"
            >
              {busy ? 'Saving…' : 'Notify me'}
            </button>
          </form>
        )}
      </div>
    </div>
  );
};

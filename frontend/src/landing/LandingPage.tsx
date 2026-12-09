import React, { useEffect, useState } from 'react';
import { Apple, ArrowRight, Play } from 'lucide-react';
import { Link, Navigate } from 'react-router-dom';
import { FALLBACK_LANDING, LandingContent, StoreLink, WaitlistPlatform, getLandingContent } from '../api/publicClient';
import { useAppState } from '../context/AppStateContext';
import { LaptopMock } from './LaptopMock';
import { NotifyModal } from './NotifyModal';

const Logo: React.FC = () => (
  <span className="inline-flex items-center gap-2.5 text-lg font-medium text-white">
    <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true">
      <rect x="3" y="5" width="28" height="26" rx="8" fill="#2AA3F0" />
      <path d="M8 27 26 7" stroke="#fff" strokeWidth="3" strokeLinecap="round" />
    </svg>
    Paysplit
  </span>
);

const StoreButton: React.FC<{
  icon: React.ReactNode;
  small: string;
  big: string;
  link: StoreLink;
  onNotify: () => void;
}> = ({ icon, small, big, link, onNotify }) => {
  const cls =
    'flex items-center gap-3 rounded-2xl bg-white/[0.06] px-5 py-3 text-left text-white ring-1 ring-white/10 transition hover:bg-white/10';
  const body = (
    <>
      {icon}
      <span>
        <span className="block text-[11px] text-white/70">{small}</span>
        <span className="block text-lg font-medium leading-tight">{big}</span>
      </span>
    </>
  );
  return link.available && link.url ? (
    <a href={link.url} className={cls} target="_blank" rel="noopener noreferrer">{body}</a>
  ) : (
    <button type="button" onClick={onNotify} className={cls} aria-label={`${big}: get notified when available`}>{body}</button>
  );
};

const STEPS = [
  { n: '1', title: 'Create & verify', body: 'Sign up, confirm your email and complete a quick identity and liveness check.' },
  { n: '2', title: 'Set your rules', body: 'Create wallets and beneficiaries, then add fixed or percentage rules with priorities.' },
  { n: '3', title: 'Get paid, split automatically', body: 'When your salary lands in your PaySplit account, every rule runs and every movement is recorded.' },
];

export const LandingPage: React.FC = () => {
  const { state } = useAppState();
  const [content, setContent] = useState<LandingContent>(FALLBACK_LANDING);
  const [notify, setNotify] = useState<WaitlistPlatform | null>(null);

  useEffect(() => {
    let cancelled = false;
    getLandingContent()
      .then((c) => !cancelled && setContent(c))
      .catch(() => undefined); // fallback copy stays in place
    return () => {
      cancelled = true;
    };
  }, []);

  if (state.isAuthenticated) return <Navigate to="/dashboard" replace />;

  return (
    <div className="min-h-screen bg-[#050505] text-white">
      <section className="relative overflow-hidden bg-[radial-gradient(900px_650px_at_0%_95%,#0b3a63_0%,transparent_62%),radial-gradient(700px_500px_at_100%_0%,#0a1a2a_0%,transparent_60%)]">
        <header className="mx-auto flex max-w-[1320px] items-center justify-between px-6 py-6">
          <span className="w-24 sm:w-32" />
          <Logo />
          <nav aria-label="Account" className="flex w-24 justify-end gap-4 text-sm sm:w-32">
            <Link to="/auth" className="text-white/80 hover:text-white">Sign in</Link>
          </nav>
        </header>

        <div className="mx-auto grid max-w-[1320px] items-center gap-10 px-6 pb-16 pt-10 lg:min-h-[640px] lg:grid-cols-[1fr_1.1fr] lg:pb-24 lg:pt-6">
          <div>
            <h1 className="text-[44px] font-normal leading-[0.98] tracking-tight sm:text-6xl lg:text-[76px]">
              {content.headline}
            </h1>
            <p className="mt-6 max-w-md text-base text-white/65">{content.subheadline}</p>
            <div className="mt-8 flex flex-wrap gap-3">
              <StoreButton icon={<Apple className="h-8 w-8" />} small="Download on the" big="App Store" link={content.appStore} onNotify={() => setNotify('ios')} />
              <StoreButton icon={<Play className="h-7 w-7" />} small="Download on the" big="Google play" link={content.googlePlay} onNotify={() => setNotify('android')} />
            </div>
            <Link to="/auth" className="mt-6 inline-flex items-center gap-2 text-sm font-medium text-[#2AA3F0] hover:underline">
              Or use the web app <ArrowRight className="h-4 w-4" />
            </Link>
          </div>
          <LaptopMock />
        </div>
      </section>

      <section aria-labelledby="how" className="mx-auto max-w-[1320px] px-6 py-20">
        <h2 id="how" className="text-3xl font-medium tracking-tight sm:text-4xl">How PaySplit works</h2>
        <ol className="mt-10 grid gap-4 md:grid-cols-3">
          {STEPS.map((s) => (
            <li key={s.n} className="rounded-3xl bg-white/[0.04] p-6 ring-1 ring-white/10">
              <span className="flex h-9 w-9 items-center justify-center rounded-full bg-[#2AA3F0] font-semibold">{s.n}</span>
              <h3 className="mt-4 text-lg font-medium">{s.title}</h3>
              <p className="mt-2 text-sm text-white/65">{s.body}</p>
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="why" className="mx-auto max-w-[1320px] px-6 pb-20">
        <h2 id="why" className="text-3xl font-medium tracking-tight sm:text-4xl">Built for money you can trust</h2>
        <div className="mt-10 grid gap-4 sm:grid-cols-2">
          {content.features.map((f) => (
            <article key={f.title} className="rounded-3xl bg-gradient-to-b from-[#0e2a44] to-[#08121c] p-6 ring-1 ring-white/10">
              <h3 className="text-lg font-medium">{f.title}</h3>
              <p className="mt-2 text-sm text-white/70">{f.body}</p>
            </article>
          ))}
        </div>
        <div className="mt-12 flex flex-col items-start justify-between gap-4 rounded-3xl bg-[#2AA3F0] p-8 sm:flex-row sm:items-center">
          <p className="text-2xl font-medium">Ready to put your salary on autopilot?</p>
          <Link to="/auth" className="rounded-2xl bg-black px-6 py-3 text-sm font-semibold text-white hover:bg-[#111]">
            Get started
          </Link>
        </div>
      </section>

      <footer className="border-t border-white/10 px-6 py-8 text-center text-sm text-white/50">
        © {new Date().getFullYear()} PaySplit. All rights reserved.
      </footer>

      <NotifyModal platform={notify} onClose={() => setNotify(null)} />
    </div>
  );
};

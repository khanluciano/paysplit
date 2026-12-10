import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { changeAdminPassword, clearAdminToken, getAdminProfile, updateAdminProfile } from './adminClient';
import { AdminHeader, Avatar, ErrorMessage, Loading, Shell, errorText, inputClass, outlineButton } from './adminUi';
import { useAdminData } from './useAdminData';
import { PasswordInput } from '../components/ui/PasswordInput';

type Msg = { ok: boolean; text: string } | null;
const Notice: React.FC<{ m: Msg }> = ({ m }) =>
  m ? m.ok ? <p role="status" className="text-sm font-medium text-emerald-700">{m.text}</p> : <ErrorMessage message={m.text} /> : null;

const Field: React.FC<{ label: string; children: React.ReactNode; className?: string }> = ({ label, children, className = '' }) => (
  <label className={`block ${className}`}>
    <span className="mb-2 block text-base text-slate-900">{label}</span>
    {children}
  </label>
);

const Group: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <section className="mb-4 last:mb-0">
    <h2 className="mb-3 px-2 text-xl text-slate-900">{title}</h2>
    <div className="rounded-3xl border border-[#E4E4E4] bg-white p-4 sm:p-5">{children}</div>
  </section>
);

export const AdminSettingsPage: React.FC = () => {
  const navigate = useNavigate();
  const { data, error, loading } = useAdminData(getAdminProfile, []);
  const [first, setFirst] = useState('');
  const [last, setLast] = useState('');
  const [phone, setPhone] = useState('');
  const [profileMsg, setProfileMsg] = useState<Msg>(null);
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [pwMsg, setPwMsg] = useState<Msg>(null);

  useEffect(() => {
    if (data) { setFirst(data.firstName); setLast(data.lastName); setPhone(data.phone); }
  }, [data]);

  const saveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await updateAdminProfile({ firstName: first.trim(), lastName: last.trim(), phone: phone.trim() });
      setProfileMsg({ ok: true, text: 'Profile updated' });
    } catch (err) { setProfileMsg({ ok: false, text: errorText(err) }); }
  };

  const savePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (next !== confirm) { setPwMsg({ ok: false, text: 'New password and confirmation do not match' }); return; }
    try {
      await changeAdminPassword(current, next);
      // The server ended every session, including this one.
      clearAdminToken();
      navigate('/admin/login', { replace: true });
    } catch (err) { setPwMsg({ ok: false, text: errorText(err) }); }
  };

  const signOut = () => { clearAdminToken(); navigate('/admin/login', { replace: true }); };

  return (
    <>
      <AdminHeader title="Setting" crumbs={[{ label: 'Dashboard', to: '/admin' }, { label: 'Setting' }]} />
      {loading && <Loading />}
      {error && <ErrorMessage message={error} />}
      {data && (
        <Shell>
          <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,2.1fr)]">
            <aside className="self-start rounded-3xl bg-gradient-to-b from-[#EAF5FF] to-[#FBFDFF] p-6">
              <div className="flex items-center gap-4">
                <Avatar name={`${data.firstName} ${data.lastName}`} size={72} />
                <div>
                  <p className="text-2xl font-medium text-slate-900">{data.firstName} {data.lastName}</p>
                  <p className="text-slate-500">Super Admin</p>
                </div>
              </div>
              <dl className="mt-6 space-y-3 border-t border-[#E4E4E4] pt-5 text-sm">
                <div className="flex justify-between gap-3"><dt className="text-slate-500">Account ID:</dt><dd className="break-all text-right text-base">{data.email}</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-slate-500">Role:</dt><dd className="text-base">Administrator</dd></div>
              </dl>
              <button type="button" onClick={signOut} className={`${outlineButton} mt-6 w-full py-4 text-base`}>Sign Out</button>
            </aside>

            <div className="rounded-3xl border border-[#E4E4E4] bg-[#F9F9F9] p-4">
              <Group title="Personal details">
                <form onSubmit={saveProfile} className="grid gap-4 sm:grid-cols-2">
                  <Field label="First name"><input required value={first} onChange={(e) => setFirst(e.target.value)} className={inputClass} /></Field>
                  <Field label="Last name"><input value={last} onChange={(e) => setLast(e.target.value)} className={inputClass} /></Field>
                  <Field label="Email address"><input readOnly value={data.email} className={`${inputClass} bg-slate-50 text-slate-500`} /></Field>
                  <Field label="Phone Number"><input value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="+234 803 567 4567" className={inputClass} /></Field>
                  <div className="space-y-3 sm:col-span-2">
                    <Notice m={profileMsg} />
                    <button type="submit" className={outlineButton}>Save changes</button>
                  </div>
                </form>
              </Group>
              <Group title="Security">
                <form onSubmit={savePassword} className="space-y-4">
                  <div>
                    <p className="text-lg text-slate-900">Password</p>
                    <p className="text-sm text-slate-500">Use at least 12 characters.</p>
                  </div>
                  <Field label="Current Password"><PasswordInput required autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} placeholder="Enter current password" className={inputClass} /></Field>
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field label="New Password"><PasswordInput required minLength={12} autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} placeholder="Enter new password" className={inputClass} /></Field>
                    <Field label="Confirm New Password"><PasswordInput required minLength={12} autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder="Re-enter new password" className={inputClass} /></Field>
                  </div>
                  <Notice m={pwMsg} />
                  <button type="submit" className={outlineButton}>Change password</button>
                </form>
              </Group>
            </div>
          </div>
        </Shell>
      )}
    </>
  );
};

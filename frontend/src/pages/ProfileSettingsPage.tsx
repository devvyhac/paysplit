import React, { useEffect, useState } from 'react';
import { Check, Copy, Lock } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { PageHeader } from '../components/layout/PageHeader';
import { ModalShell } from '../components/modals/ModalShell';
import { WalletCompactRow } from '../components/WalletCardTile';
import { useAppState } from '../context/AppStateContext';
import { customerApi, customerError } from '../api/customer';
import type { Customer } from '../api/customer';
import { koboToNairaString, nairaToKobo } from '../lib/money';

interface ProfileSettingsPageProps {
  onOpenAccountDetails: () => void;
}

export const ProfileSettingsPage: React.FC<ProfileSettingsPageProps> = ({
  onOpenAccountDetails,
}) => {
  const { state, updateProfile, updateNotificationPrefs } = useAppState();
  const navigate = useNavigate();
  const demo = state.isDemoSession;

  const [firstName, setFirstName] = useState(state.user.firstName);
  const [lastName, setLastName] = useState(state.user.lastName);
  const [email, setEmail] = useState(state.user.email);
  const [phone, setPhone] = useState(state.user.phone);
  const [employerName, setEmployerName] = useState(state.user.employerName);
  const [salaryInput, setSalaryInput] = useState(
    state.user.monthlySalaryKobo > 0
      ? koboToNairaString(state.user.monthlySalaryKobo).replace(/,/g, '')
      : ''
  );
  const [payday, setPayday] = useState<number | null>(demo ? state.user.expectedPaydayDay || 25 : null);
  const [country, setCountry] = useState('NG');
  const [customer, setCustomer] = useState<Customer | null>(null);
  const [saving, setSaving] = useState(false);
  const [profileError, setProfileError] = useState('');
  const [loadAttempt, setLoadAttempt] = useState(0);

  useEffect(() => {
    if (demo) return;
    let cancelled = false;
    setProfileError('');
    customerApi.get().then((data) => {
      if (!cancelled) setCustomer(data);
    }).catch((error: unknown) => {
      if (!cancelled) setProfileError(customerError(error, 'Could not load your profile.'));
    });
    return () => { cancelled = true; };
  }, [demo, loadAttempt]);

  useEffect(() => {
    if (!customer) return;
    setFirstName(customer.first_name);
    setLastName(customer.last_name);
    setEmail(customer.email);
    setPhone(customer.profile?.phone ?? '');
    setCountry(customer.profile?.country ?? 'NG');
    setPayday(customer.profile?.expected_salary_day ?? null);
  }, [customer]);

  const [notifTab, setNotifTab] = useState<'push' | 'sms' | 'email'>('push');
  const [copiedId, setCopiedId] = useState(false);
  const [copiedAcct, setCopiedAcct] = useState(false);
  const [savedBanner, setSavedBanner] = useState(false);
  const [passwordModalOpen, setPasswordModalOpen] = useState(false);
  const [passwordDone, setPasswordDone] = useState(false);

  const copyText = async (val: string, kind: 'id' | 'acct') => {
    try {
      await navigator.clipboard.writeText(val);
    } catch {
      // ignore
    }
    if (kind === 'id') {
      setCopiedId(true);
      setTimeout(() => setCopiedId(false), 1500);
    } else {
      setCopiedAcct(true);
      setTimeout(() => setCopiedAcct(false), 1500);
    }
  };

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    setProfileError('');
    setSavedBanner(false);
    if (demo) {
      updateProfile({ firstName, lastName, email, phone, employerName,
        monthlySalaryKobo: nairaToKobo(salaryInput), expectedPaydayDay: payday ?? 25 });
      setSavedBanner(true);
      return;
    }
    if (saving || !customer) return;
    setSaving(true);
    let profileSaved = false;
    try {
      const profile = await customerApi.saveProfile({
        country: country.trim(), phone: phone.trim(), expected_salary_day: payday,
      });
      profileSaved = true;
      setPhone(profile.phone);
      setCountry(profile.country);
      setPayday(profile.expected_salary_day);
      updateProfile({ phone: profile.phone, expectedPaydayDay: profile.expected_salary_day ?? 0 });
      const updated = firstName.trim() === customer.first_name && lastName.trim() === customer.last_name
        ? customer
        : await customerApi.saveNames(firstName.trim(), lastName.trim());
      setCustomer({ ...updated, profile });
      updateProfile({ firstName: updated.first_name, lastName: updated.last_name });
      setSavedBanner(true);
    } catch (error) {
      const message = customerError(error, 'Could not save your profile.');
      setProfileError(profileSaved ? `Contact details saved. Name update failed. ${message}` : message);
    } finally {
      setSaving(false);
    }
  };

  const togglePref = (key: keyof typeof state.notificationPrefs.push) => {
    const current = state.notificationPrefs[notifTab];
    updateNotificationPrefs({
      ...state.notificationPrefs,
      [notifTab]: {
        ...current,
        [key]: !current[key],
      },
    });
  };

  const notifLabels: { key: keyof typeof state.notificationPrefs.push; label: string }[] = [
    { key: 'salaryReceived', label: 'Salary inflow received & confirmed in ledger' },
    { key: 'splitCompleted', label: 'Automated split run completed successfully' },
    { key: 'ruleSkipped', label: 'Rule skipped due to insufficient remaining salary' },
    { key: 'weeklySummary', label: 'Weekly savings & allocation progress digest' },
  ];

  const initials = `${state.user.firstName?.[0] ?? 'P'}${state.user.lastName?.[0] ?? 'C'}`.toUpperCase();

  return (
    <main className="mx-auto max-w-[1320px] px-4 py-6 sm:px-6">
      <PageHeader
        title="Profile & Setting"
        breadcrumbs={[{ label: 'Dashboard', to: '/dashboard' }, { label: 'Profile & Setting' }]}
      />

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Left Column matching Profile & Setting.svg */}
        <div className="space-y-5 lg:col-span-4">
          <div className="ice-card rounded-3xl p-5">
            <div className="flex items-center gap-3.5">
              <div className="flex h-14 w-14 items-center justify-center rounded-full bg-slate-900 text-lg font-bold text-white">
                {initials}
              </div>
              <div>
                <h2 className="text-lg font-bold text-slate-900">
                  {state.user.firstName} {state.user.lastName}
                </h2>
                <p className="text-xs text-slate-500">{state.user.tierLabel}</p>
              </div>
            </div>

            <div className="mt-5 space-y-2.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-slate-500">Account ID:</span>
                <button
                  type="button"
                  onClick={() => copyText(state.user.accountCode, 'id')}
                  className="inline-flex items-center gap-1.5 font-semibold text-slate-900"
                >
                  {state.user.accountCode}
                  {copiedId ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                </button>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-slate-500">Member since:</span>
                <span className="font-medium text-slate-900">{state.user.memberSince}</span>
              </div>
            </div>

            {state.user.kycStatus !== 'VERIFIED' && (
              <button
                type="button"
                onClick={() => navigate('/kyc')}
                className="mt-5 w-full rounded-xl bg-[#24A0ED] py-2.5 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
              >
                Complete KYC Verification
              </button>
            )}
          </div>

          {/* Account Details Card */}
          <div className="rounded-3xl border border-[#E4E4E4] bg-white p-5 shadow-card">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-slate-900">Account Details</h3>
              <button
                type="button"
                onClick={onOpenAccountDetails}
                className="text-xs font-semibold text-[#24A0ED] hover:underline"
              >
                Simulate Pay-In
              </button>
            </div>

            <div className="mt-3 rounded-2xl border border-[#E4E4E4] bg-[#FBFDFF] p-4">
              <div className="flex items-start justify-between">
                <div>
                  <p className="text-[11px] text-slate-500">Account Number:</p>
                  <p className="mt-0.5 text-2xl font-bold tracking-tight text-slate-900">
                    {state.user.dvaAccountNumber}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => copyText(state.user.dvaAccountNumber, 'acct')}
                  className="rounded-lg p-1.5 text-slate-600 hover:bg-slate-100"
                >
                  {copiedAcct ? <Check className="h-4 w-4 text-emerald-600" /> : <Copy className="h-4 w-4" />}
                </button>
              </div>

              <p className="mt-3 text-[11px] text-slate-500">Account Name:</p>
              <p className="text-xs font-semibold text-slate-900">{state.user.dvaAccountName}</p>
              <p className="mt-2 text-[11px] text-slate-500">Bank Name:</p>
              <p className="text-xs font-semibold text-slate-900">{state.user.dvaBankName}</p>
            </div>

            <h3 className="mb-2.5 mt-5 text-sm font-semibold text-slate-900">Wallets</h3>
            <div className="space-y-2">
              {state.wallets.length === 0 ? (
                <p className="text-xs text-slate-500">No wallets created yet.</p>
              ) : (
                state.wallets.map((w) => (
                  <WalletCompactRow
                    key={w.id}
                    wallet={w}
                    onClick={() => navigate(`/destinations/wallet/${w.id}`)}
                  />
                ))
              )}
            </div>
          </div>
        </div>

        {/* Right Column */}
        <div className="space-y-5 lg:col-span-8">
          <form onSubmit={handleSaveProfile} className="rounded-3xl border border-[#E4E4E4] bg-white p-6 shadow-card space-y-6">
            {profileError && <p role="alert" className="text-sm text-red-700">{profileError}</p>}
            {!demo && !customer && (profileError
              ? <button type="button" onClick={() => setLoadAttempt((value) => value + 1)}>Retry loading profile</button>
              : <p role="status">Loading profile…</p>)}
            <fieldset disabled={saving || (!demo && !customer)} className="space-y-6">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">Personal details</h3>
              <div className="mt-3.5 grid grid-cols-1 gap-3.5 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-xs text-slate-600">First name</label>
                  <input
                    type="text"
                    aria-label="First name"
                    value={firstName}
                    required
                    onChange={(e) => setFirstName(e.target.value)}
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs text-slate-600">Last name</label>
                  <input
                    type="text"
                    aria-label="Last name"
                    value={lastName}
                    required
                    onChange={(e) => setLastName(e.target.value)}
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs text-slate-600">Email address</label>
                  <input
                    type="email"
                    aria-label="Email address"
                    value={email}
                    readOnly={!demo}
                    onChange={(e) => setEmail(e.target.value)}
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs text-slate-600">Phone Number</label>
                  <input
                    type="tel"
                    aria-label="Phone number"
                    value={phone}
                    required={!demo}
                    onChange={(e) => setPhone(e.target.value)}
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>
                {!demo && <label className="block text-xs text-slate-600">
                  Country code
                  <input required minLength={2} maxLength={2} value={country}
                    onChange={(event) => setCountry(event.target.value)}
                    className="mt-1 block w-full rounded-xl border border-slate-200 px-3 py-2.5 text-sm" />
                </label>}
              </div>
            </div>

            <div className="border-t border-slate-100 pt-5">
              <h3 className="text-sm font-semibold text-slate-900">Salary Income Source</h3>
              <div className="mt-3.5 space-y-3.5">
                {demo && <div>
                  <label className="mb-1 block text-xs text-slate-600">Employer</label>
                  <input
                    type="text"
                    value={employerName}
                    onChange={(e) => setEmployerName(e.target.value)}
                    placeholder="e.g. Talent Nation"
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>}
                <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
                  {demo && <div>
                    <label className="mb-1 block text-xs text-slate-600">Monthly Salary Amount (₦)</label>
                    <input
                      type="text"
                      value={salaryInput}
                      onChange={(e) => setSalaryInput(e.target.value)}
                      placeholder="850000"
                      className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                    />
                  </div>}
                  <div>
                    <label className="mb-1 block text-xs text-slate-600">Expected Payday Day of Month</label>
                    <select
                      aria-label="Expected payday"
                      value={payday ?? ''}
                      onChange={(e) => setPayday(e.target.value ? Number(e.target.value) : null)}
                      className="w-full rounded-xl border border-[#E4E4E4] bg-white px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                    >
                      {!demo && <option value="">Select day</option>}
                      {Array.from({ length: 31 }, (_, index) => index + 1).map((d) => (
                        <option key={d} value={d}>
                          {d}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
              </div>
            </div>

            <div className="flex items-center justify-between pt-1">
              {savedBanner ? (
                <span role="status" className="text-xs font-medium text-emerald-600">Profile saved.</span>
              ) : (
                <span />
              )}
              <button
                type="submit"
                className="rounded-xl bg-[#24A0ED] px-5 py-2.5 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
              >
                {saving ? 'Saving…' : 'Save Changes'}
              </button>
            </div>
            </fieldset>
          </form>

          {/* Notifications */}
          <div className="rounded-3xl border border-[#E4E4E4] bg-white p-6 shadow-card">
            <h3 className="text-sm font-semibold text-slate-900">Notifications</h3>

            <div className="mt-3 inline-flex rounded-xl border border-[#E4E4E4] bg-slate-50 p-1 text-xs">
              {(
                [
                  { id: 'push', label: 'Push Notifications' },
                  { id: 'sms', label: 'SMS Alerts' },
                  { id: 'email', label: 'Email Notifications' },
                ] as const
              ).map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setNotifTab(t.id)}
                  className={`rounded-lg px-3 py-1.5 font-medium transition ${
                    notifTab === t.id ? 'bg-[#EAF6FF] text-[#24A0ED] font-semibold' : 'text-slate-500'
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>

            <div className="mt-4 divide-y divide-slate-100">
              {notifLabels.map((item) => {
                const enabled = state.notificationPrefs[notifTab][item.key];
                return (
                  <div key={item.key} className="flex items-center justify-between py-3">
                    <span className="text-xs text-slate-700">{item.label}</span>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={enabled}
                      onClick={() => togglePref(item.key)}
                      className={`relative h-6 w-11 rounded-full transition ${
                        enabled ? 'bg-[#24A0ED]' : 'bg-slate-200'
                      }`}
                    >
                      <span
                        className={`block h-5 w-5 translate-y-0.5 rounded-full bg-white shadow transition ${
                          enabled ? 'translate-x-5' : 'translate-x-0.5'
                        }`}
                      />
                    </button>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Security */}
          <div className="rounded-3xl border border-[#E4E4E4] bg-white p-6 shadow-card">
            <h3 className="text-sm font-semibold text-slate-900">Security</h3>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#E4E4E4] p-4">
              <div>
                <p className="text-xs font-semibold text-slate-900">Password</p>
                <p className="text-[11px] text-slate-400">Last updated recently</p>
              </div>
              <button
                type="button"
                onClick={() => {
                  setPasswordDone(false);
                  setPasswordModalOpen(true);
                }}
                className="rounded-xl border border-[#24A0ED] px-4 py-2 text-xs font-semibold text-[#24A0ED] hover:bg-[#F4F9FF]"
              >
                Change password
              </button>
            </div>
          </div>
        </div>
      </div>

      <ModalShell
        open={passwordModalOpen}
        onClose={() => setPasswordModalOpen(false)}
        title="Change Password"
        subtitle="Update your PaySplit sign-in credentials"
        maxWidthClass="max-w-md"
      >
        {passwordDone ? (
          <div className="py-4 text-center">
            <p className="text-sm font-semibold text-emerald-700">Password updated in sandbox session.</p>
            <button
              type="button"
              onClick={() => setPasswordModalOpen(false)}
              className="mt-4 rounded-xl bg-[#24A0ED] px-5 py-2 text-xs font-semibold text-white"
            >
              Done
            </button>
          </div>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              setPasswordDone(true);
            }}
            className="space-y-3.5"
          >
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Current Password</label>
              <div className="relative">
                <input
                  type="password"
                  required
                  className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm"
                />
                <Lock className="absolute right-3 top-3 h-4 w-4 text-slate-400" />
              </div>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">New Password</label>
              <input
                type="password"
                required
                minLength={8}
                className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm"
              />
            </div>
            <button
              type="submit"
              className="w-full rounded-xl bg-[#24A0ED] py-2.5 text-sm font-semibold text-white hover:bg-[#1B8CD4]"
            >
              Update Password
            </button>
          </form>
        )}
      </ModalShell>
    </main>
  );
};

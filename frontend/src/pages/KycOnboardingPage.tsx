import React, { useEffect, useState } from 'react';
import { Check, ChevronLeft, ChevronRight, IdCard, Lock, ShieldCheck, UserCheck } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import { PageHeader } from '../components/layout/PageHeader';
import { useAppState } from '../context/AppStateContext';
import { customerApi, customerError, kycProfilePatch } from '../api/customer';
import type { KycStatus } from '../api/customer';
import { NigerianIdType } from '../types/paysplit';

const DemoKycOnboardingPage: React.FC = () => {
  const { state, completeKyc } = useAppState();
  const navigate = useNavigate();

  const [step, setStep] = useState<1 | 2 | 3>(state.user.kycStatus === 'VERIFIED' ? 3 : 1);
  const [firstName, setFirstName] = useState(state.user.firstName);
  const [lastName, setLastName] = useState(state.user.lastName);
  const [phone, setPhone] = useState(state.user.phone);
  const [idType, setIdType] = useState<NigerianIdType>('BVN');
  const [idNumber, setIdNumber] = useState('');
  const [otpCode, setOtpCode] = useState('482910');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(state.user.kycStatus === 'VERIFIED');

  const stepsMeta = [
    { num: 1, title: 'Profile Basics' },
    { num: 2, title: 'Identity Verification' },
    { num: 3, title: 'Biometrics & OTP' },
  ] as const;

  const handleIdentityContinue = () => {
    setError(null);
    const cleaned = idNumber.replace(/\D/g, '');
    if (cleaned.length !== 11) {
      setError(`Please enter a valid 11-digit ${idType}.`);
      return;
    }
    setIdNumber(cleaned);
    setStep(3);
  };

  const handleCompleteVerification = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (otpCode.trim().length < 4) {
      setError('Please enter the 6-digit OTP confirmation code.');
      return;
    }
    setLoading(true);
    const res = await completeKyc({
      firstName,
      lastName,
      phone,
      idType,
      idNumber: idNumber || '22234918239',
    });
    setLoading(false);
    if (!res.verified) {
      setError(res.reason ?? 'Verification failed');
      setStep(2);
      return;
    }
    setSuccess(true);
  };

  return (
    <main className="mx-auto max-w-[1160px] px-4 py-6 sm:px-6">
      <PageHeader
        title="Complete KYC"
        breadcrumbs={[{ label: 'Dashboard', to: '/dashboard' }, { label: 'Onboarding' }]}
      />

      <div className="grid overflow-hidden rounded-3xl border border-[#E4E4E4] bg-white shadow-card lg:grid-cols-12">
        {/* Left Ice-Blue Stepper Panel matching KYC-1.svg */}
        <div className="ice-card flex flex-col items-center justify-center p-8 text-center lg:col-span-4 border-b lg:border-b-0 lg:border-r border-[#E4E4E4]">
          <div className="mb-8 flex h-20 w-20 items-center justify-center rounded-2xl bg-white text-[#24A0ED] shadow-sm border border-[#DCEBFB]">
            <IdCard className="h-10 w-10" />
          </div>

          <div className="space-y-6">
            {stepsMeta.map((s) => {
              const isDone = step > s.num || success;
              const isActive = step === s.num && !success;
              return (
                <div key={s.num} className="flex flex-col items-center">
                  <div
                    className={`flex h-7 w-7 items-center justify-center rounded-full text-xs font-bold ${
                      isDone
                        ? 'bg-slate-900 text-white'
                        : isActive
                        ? 'bg-[#24A0ED] text-white'
                        : 'border border-slate-300 bg-white text-slate-400'
                    }`}
                  >
                    {isDone ? <Check className="h-3.5 w-3.5" /> : s.num}
                  </div>
                  <span
                    className={`mt-1.5 text-sm font-medium ${
                      isActive ? 'text-[#24A0ED]' : isDone ? 'text-slate-700' : 'text-slate-400'
                    }`}
                  >
                    {s.title}
                  </span>
                </div>
              );
            })}
          </div>

          <p className="mt-10 max-w-xs text-xs leading-relaxed text-slate-500">
            Your identifier is encrypted and transmitted via TLS to the approved verification provider. It is never stored in plaintext.
          </p>
        </div>

        {/* Right Form Panel */}
        <div className="p-6 sm:p-10 lg:col-span-8">
          <div className="mb-6 flex items-center justify-between text-xs">
            <button
              type="button"
              onClick={() => (step > 1 ? setStep((s) => (s - 1) as 1 | 2 | 3) : navigate('/dashboard'))}
              className="inline-flex items-center gap-1 font-medium text-slate-600 hover:text-slate-900"
            >
              <ChevronLeft className="h-4 w-4" />
              Previous
            </button>
            <button
              type="button"
              onClick={() => navigate('/dashboard')}
              className="inline-flex items-center gap-1 font-medium text-[#24A0ED] hover:underline"
            >
              Return to Dashboard
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>

          {success ? (
            <div className="rounded-2xl border border-emerald-200 bg-emerald-50/70 p-8 text-center">
              <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-emerald-500 text-white">
                <UserCheck className="h-6 w-6" />
              </div>
              <h2 className="text-xl font-semibold text-slate-900">KYC Verification Approved</h2>
              <p className="mt-2 text-xs text-slate-600">
                Your Nigeria {state.user.kycIdType ?? idType} has been verified. Automated salary splits and Providus DVA payouts are now unlocked.
              </p>
              <div className="mt-6 flex flex-wrap justify-center gap-3">
                <button
                  type="button"
                  onClick={() => navigate('/split-rules')}
                  className="rounded-xl bg-[#24A0ED] px-5 py-2.5 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
                >
                  Configure Split Rules
                </button>
                <button
                  type="button"
                  onClick={() => navigate('/dashboard')}
                  className="rounded-xl border border-[#E4E4E4] bg-white px-5 py-2.5 text-xs font-medium text-slate-700"
                >
                  Go to Dashboard
                </button>
              </div>
            </div>
          ) : step === 1 ? (
            <div className="space-y-5">
              <div>
                <h2 className="text-2xl font-semibold text-slate-900">Profile Basics</h2>
                <p className="mt-1 text-xs text-slate-500">
                  Confirm your legal name and phone number matching your Nigerian BVN or NIN record.
                </p>
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label className="mb-1.5 block text-xs font-medium text-slate-700">First Name *</label>
                  <input
                    type="text"
                    value={firstName}
                    onChange={(e) => setFirstName(e.target.value)}
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>
                <div>
                  <label className="mb-1.5 block text-xs font-medium text-slate-700">Last Name *</label>
                  <input
                    type="text"
                    value={lastName}
                    onChange={(e) => setLastName(e.target.value)}
                    className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-700">Phone Number *</label>
                <input
                  type="tel"
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm focus:border-[#24A0ED] focus:outline-none"
                />
              </div>

              <button
                type="button"
                onClick={() => setStep(2)}
                className="w-full rounded-xl bg-[#24A0ED] py-3 text-sm font-semibold text-white hover:bg-[#1B8CD4]"
              >
                Continue to Identity Verification
              </button>
            </div>
          ) : step === 2 ? (
            <div className="space-y-5">
              <div>
                <h2 className="text-2xl font-semibold text-slate-900">Select Verification Region</h2>
                <p className="mt-1 text-xs text-slate-500">
                  Provide government identification credentials corresponding to your country.
                </p>
              </div>

              {/* Region Cards matching KYC-1.svg: Nigeria active, International ID disabled Coming soon */}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="flex items-start justify-between rounded-2xl border-2 border-slate-900 bg-white p-4">
                  <div>
                    <p className="text-sm font-semibold text-slate-900">Nigeria Identity</p>
                    <p className="mt-0.5 text-xs text-slate-500">BVN + NIN</p>
                  </div>
                  <span className="flex h-5 w-5 items-center justify-center rounded-full border-2 border-slate-900">
                    <span className="h-2.5 w-2.5 rounded-full bg-slate-900" />
                  </span>
                </div>

                <div
                  aria-disabled="true"
                  className="flex cursor-not-allowed items-start justify-between rounded-2xl border border-slate-200 bg-slate-50/70 p-4 opacity-70"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <p className="text-sm font-semibold text-slate-500">International ID</p>
                      <span className="rounded-full bg-slate-200 px-2 py-0.5 text-[10px] font-semibold text-slate-600">
                        Coming soon
                      </span>
                    </div>
                    <p className="mt-0.5 text-xs text-slate-400">Passport / Driver's License</p>
                  </div>
                  <Lock className="h-4 w-4 text-slate-400" />
                </div>
              </div>

              <div>
                <label className="mb-2 block text-xs font-medium text-slate-700">
                  Select Identity Verification Method *
                </label>
                <div className="inline-flex rounded-xl border border-[#E4E4E4] bg-slate-50 p-1">
                  <button
                    type="button"
                    onClick={() => setIdType('BVN')}
                    className={`rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                      idType === 'BVN' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
                    }`}
                  >
                    Bank Verification Number (BVN)
                  </button>
                  <button
                    type="button"
                    onClick={() => setIdType('NIN')}
                    className={`rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                      idType === 'NIN' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
                    }`}
                  >
                    National ID (NIN)
                  </button>
                </div>

                <input
                  type="text"
                  maxLength={11}
                  value={idNumber}
                  onChange={(e) => setIdNumber(e.target.value.replace(/\D/g, ''))}
                  placeholder="e.g. 22234918239"
                  className="mt-3 w-full rounded-xl border border-[#E4E4E4] px-3.5 py-3 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
                />
                <p className="mt-2 text-[11px] text-slate-500">
                  Dial *565*0# on your registered mobile number to check BVN. Any 11-digit number (except 00000000000) verifies in mock mode.
                </p>
              </div>

              {error && (
                <div className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                  {error}
                </div>
              )}

              <button
                type="button"
                onClick={handleIdentityContinue}
                className="w-full rounded-xl bg-[#24A0ED] py-3 text-sm font-semibold text-white hover:bg-[#1B8CD4]"
              >
                Verify {idType}
              </button>
            </div>
          ) : (
            <form onSubmit={handleCompleteVerification} className="space-y-5">
              <div>
                <h2 className="text-2xl font-semibold text-slate-900">Biometrics & OTP Confirmation</h2>
                <p className="mt-1 text-xs text-slate-500">
                  Confirm the one-time code sent to {phone || state.user.phone} to finalize your {idType} verification.
                </p>
              </div>

              <div className="rounded-2xl border border-[#CBE6FC] bg-[#F4F9FF] p-4 flex items-center gap-3">
                <ShieldCheck className="h-6 w-6 text-[#24A0ED]" />
                <div className="text-xs text-slate-700">
                  <p className="font-semibold text-slate-900">Liveness Check Passed (Sandbox)</p>
                  <p>{idType} ending in {idNumber.slice(-4) || '8239'} ready for final confirmation.</p>
                </div>
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-medium text-slate-700">6-Digit OTP Code *</label>
                <input
                  type="text"
                  maxLength={6}
                  value={otpCode}
                  onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, ''))}
                  className="w-full rounded-xl border border-[#E4E4E4] px-3.5 py-3 text-center text-lg font-bold tracking-[0.4em] text-slate-900 focus:border-[#24A0ED] focus:outline-none"
                />
              </div>

              {error && (
                <div className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                  {error}
                </div>
              )}

              <button
                type="submit"
                disabled={loading}
                className="w-full rounded-xl bg-[#24A0ED] py-3 text-sm font-semibold text-white hover:bg-[#1B8CD4] disabled:opacity-60"
              >
                {loading ? 'Verifying Identity...' : 'Confirm & Unlock Splits'}
              </button>
            </form>
          )}
        </div>
      </div>
    </main>
  );
};

const fieldClass = 'block w-full rounded-xl border border-slate-200 px-3 py-2.5 text-sm';
const actionClass = 'rounded-xl bg-[#24A0ED] px-5 py-2.5 text-sm font-semibold text-white disabled:opacity-50';

function readSelfie(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

const LiveKycOnboardingPage: React.FC = () => {
  const { updateProfile } = useAppState();
  const [status, setStatus] = useState<KycStatus | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [idType, setIdType] = useState<'bvn' | 'nin'>('bvn');
  const [identifier, setIdentifier] = useState('');
  const [code, setCode] = useState('');

  const applyStatus = (result: KycStatus) => {
    setStatus(result);
    setIdentifier('');
    setCode('');
  };

  useEffect(() => {
    let cancelled = false;
    customerApi.getKyc().then((result) => {
      if (!cancelled) {
        setStatus(result);
        if (result.id_type === 'nin' || result.id_type === 'bvn') setIdType(result.id_type);
      }
    }).catch((reason: unknown) => {
      if (!cancelled) setError(customerError(reason, 'Could not load your verification status.'));
    }).finally(() => {
      if (!cancelled) setLoading(false);
    });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (!status) return;
    updateProfile(kycProfilePatch(status));
  }, [status, updateProfile]);

  const request = async (operation: () => Promise<KycStatus>) => {
    if (loading) return;
    setLoading(true);
    setError('');
    try {
      applyStatus(await operation());
    } catch (reason) {
      setError(customerError(reason, 'Could not complete this verification step. Try again.'));
    } finally {
      setLoading(false);
    }
  };

  const action = status?.next_action;
  const starting = action === 'start_kyc' || action === 'restart_kyc';
  const needsSelfie = action === 'submit_liveness' || (starting && idType === 'bvn');
  const submit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (starting && !needsSelfie) void request(() => customerApi.startKyc(idType, identifier.trim()));
    if (action === 'submit_code') void request(() => customerApi.submitCode(code.trim()));
    if (needsSelfie) {
      const selfie = new FormData(event.currentTarget).get('selfie');
      if (!(selfie instanceof File) || !selfie.size) return;
      if (selfie.size > 3_749_950) {
        setError('Choose a selfie smaller than 3.75 MB.');
        return;
      }
      void request(async () => {
        const image = await readSelfie(selfie);
        return starting
          ? customerApi.startKyc(idType, identifier.trim(), image)
          : customerApi.submitLiveness(image);
      });
    }
  };

  return (
    <main className="mx-auto max-w-[1160px] px-4 py-6 sm:px-6">
      <PageHeader title="Complete KYC" breadcrumbs={[{ label: 'Dashboard', to: '/dashboard' }, { label: 'Onboarding' }]} />
      <section className="mx-auto max-w-2xl space-y-5 rounded-3xl border border-slate-200 bg-white p-6 shadow-card">
        <div className="flex items-center gap-3">
          <IdCard className="h-7 w-7 text-[#24A0ED]" />
          <h2 className="text-xl font-semibold">Identity verification</h2>
        </div>
        {status && <p role="status" className="text-sm font-medium capitalize">
          {status.overall_status.replace(/_/g, ' ')}
          {status.identifier_masked && ` · ${status.id_type?.toUpperCase()} ${status.identifier_masked}`}
        </p>}
        {status?.failure_reason && <p className="text-sm text-red-700">{status.failure_reason}</p>}
        {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
        {loading && <p role="status" className="text-sm">Loading verification…</p>}
        {starting && <Link to="/profile" className="text-sm text-sky-700 underline">Edit country and phone in your profile</Link>}
        {(starting || action === 'submit_code' || action === 'submit_liveness') && (
          <form onSubmit={submit}>
            <fieldset disabled={loading} className="space-y-4">
              {starting && <>
                <label className="block text-sm">ID type
                  <select className={fieldClass} value={idType} onChange={(event) => setIdType(event.target.value === 'nin' ? 'nin' : 'bvn')}>
                    <option value="bvn">BVN</option><option value="nin">NIN</option>
                  </select>
                </label>
                <label className="block text-sm">{idType.toUpperCase()} number
                  <input className={fieldClass} value={identifier} onChange={(event) => setIdentifier(event.target.value)}
                    required inputMode="numeric" pattern="[0-9]{11}" maxLength={11} autoComplete="off" />
                </label>
              </>}
              {action === 'submit_code' && <label className="block text-sm">Verification code
                <input className={fieldClass} value={code} onChange={(event) => setCode(event.target.value)}
                  required minLength={4} maxLength={12} autoComplete="one-time-code" />
              </label>}
              {needsSelfie && <label className="block text-sm">Selfie
                <input key={status?.verification_id ?? ''} className={fieldClass} type="file" name="selfie" accept="image/jpeg,image/png" capture="user" required />
              </label>}
              <button className={actionClass} type="submit">
                {starting ? 'Start verification' : action === 'submit_code' ? 'Submit code' : 'Submit selfie'}
              </button>
            </fieldset>
          </form>
        )}
        {action === 'await_verification' && <p className="text-sm">Your verification is being reviewed.</p>}
        {action === 'complete' && <Link className="text-sm text-sky-700 underline" to="/dashboard">Back to dashboard</Link>}
        {status && !starting && !['submit_code', 'submit_liveness', 'await_verification', 'complete'].includes(status.next_action)
          && <p role="alert" className="text-sm">The next verification step is unavailable. Refresh your status.</p>}
        {action !== 'complete' && <button type="button" disabled={loading} className="text-sm text-sky-700 underline disabled:opacity-50"
          onClick={() => void request(customerApi.getKyc)}>Refresh verification status</button>}
      </section>
    </main>
  );
};

export const KycOnboardingPage: React.FC = () => {
  const { state } = useAppState();
  return state.isDemoSession ? <DemoKycOnboardingPage /> : <LiveKycOnboardingPage />;
};

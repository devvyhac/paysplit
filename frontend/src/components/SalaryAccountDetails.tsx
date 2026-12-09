import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { Link } from 'react-router-dom';
import { salaryAccountApi, salaryAccountError } from '../api/salaryAccount';
import type { SalaryAccount } from '../api/salaryAccount';

type AccountView =
  | { kind: 'loading' | 'missing' | 'pending' | 'needs-review' | 'failed' | 'load-error' | 'setup-error' | 'kyc' | 'email' }
  | { kind: 'active'; number: string; name: string; bank: string; simulated: boolean };

function accountView(account: SalaryAccount): AccountView {
  if (account.status === 'active' && account.account_number?.trim() &&
      account.account_name?.trim() && account.bank_name?.trim()) {
    return { kind: 'active', number: account.account_number, name: account.account_name, bank: account.bank_name, simulated: account.provider === 'simulator' };
  }
  if (account.status === 'pending' && account.last_error) return { kind: 'needs-review' };
  if (account.status === 'pending' || account.status === 'failed') return { kind: account.status };
  return { kind: 'load-error' };
}

function errorView(error: unknown, provision: boolean): AccountView {
  const { status, code } = salaryAccountError(error);
  if (!provision && status === 404 && code === 'COLLECTION_ACCOUNT_NOT_FOUND') return { kind: 'missing' };
  if (provision && status === 409 && code === 'PROVISIONING_OUTCOME_UNKNOWN') return { kind: 'needs-review' };
  if (provision && status === 409 && code === 'PROVISIONING_IN_PROGRESS') return { kind: 'pending' };
  if (provision && status === 403 && code === 'KYC_REQUIRED') return { kind: 'kyc' };
  if (provision && status === 403 && code === 'EMAIL_NOT_VERIFIED') return { kind: 'email' };
  if (provision && status === 502) return { kind: 'failed' };
  return { kind: provision ? 'setup-error' : 'load-error' };
}

const accountMessages = {
  loading: 'Loading your salary account…',
  missing: 'Set up a salary account to get your dedicated account details.',
  pending: 'Your salary account setup is in progress.',
  'needs-review': 'Your salary account setup needs review. Contact support before trying again.',
  failed: 'Salary account setup failed. Please try again.',
  'load-error': 'Could not load your salary account. Please reload to try again.',
  'setup-error': 'Could not complete salary account setup. Please try again.',
  kyc: 'Complete identity verification before setting up your salary account.',
  email: 'Verify your email using the link in your inbox before setting up your salary account.',
};

interface SalaryAccountDetailsProps {
  demo: boolean;
  onNavigate?: () => void;
  inline?: boolean;
}

export const SalaryAccountDetails: React.FC<SalaryAccountDetailsProps> = ({ demo, onNavigate, inline = false }) => {
  const [view, setView] = useState<AccountView>({ kind: 'loading' });
  const [busy, setBusy] = useState(false);
  const [copyStatus, setCopyStatus] = useState<'idle' | 'copied' | 'failed'>('idle');
  const request = useRef<AbortController | null>(null);

  const fetchAccount = useCallback(async (provision: boolean) => {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    try {
      const account = await (provision ? salaryAccountApi.provision : salaryAccountApi.get)(controller.signal);
      if (!controller.signal.aborted) setView(accountView(account));
    } catch (error) {
      if (!controller.signal.aborted) setView(errorView(error, provision));
    } finally {
      if (request.current === controller) {
        request.current = null;
        setBusy(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!demo) void fetchAccount(false);
    return () => {
      request.current?.abort();
      request.current = null;
    };
  }, [demo, fetchAccount]);

  const copyNumber = async (number: string) => {
    try {
      await navigator.clipboard.writeText(number);
      setCopyStatus('copied');
    } catch {
      setCopyStatus('failed');
    }
  };

  const canProvision = view.kind === 'missing' || view.kind === 'failed' || view.kind === 'setup-error';
  const canRefresh = view.kind === 'pending' || view.kind === 'needs-review' || view.kind === 'load-error' || view.kind === 'email';

  return (
    <>
      {demo ? (
        <p className="text-sm text-slate-700">Sign in to set up your salary account.</p>
      ) : view.kind === 'active' ? (
        <div className={inline ? 'relative' : 'rounded-2xl border border-[#E4E4E4] bg-[#F8FBFF] p-4'}>
          {view.simulated ? (
            <p className="mb-3 text-sm font-semibold text-amber-800">Simulated account · Test credits only</p>
          ) : !inline && (
            <p className="mb-4 text-sm text-slate-700">Share these bank details with your employer for salary transfers.</p>
          )}
          <div className={inline ? undefined : 'flex items-start justify-between gap-4'}>
            <dl className={inline ? 'space-y-3' : 'space-y-2'}>
              <div className={inline ? 'pr-8' : undefined}>
                <dt className="text-xs text-slate-500">Account Number{inline && ':'}</dt>
                <dd className={inline
                  ? 'mt-1 break-all text-[clamp(1.5rem,3vw,2.5rem)] font-semibold leading-tight text-slate-950'
                  : 'text-2xl font-bold text-slate-900'}>
                  {view.number}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Account Name{inline && ':'}</dt>
                <dd className="break-words text-sm font-medium text-slate-900">{view.name}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Bank Name{inline && ':'}</dt>
                <dd className="break-words text-sm font-medium text-slate-900">{view.bank}</dd>
              </div>
            </dl>
            <button
              type="button"
              aria-label={inline ? 'Copy account number' : undefined}
              title={inline ? 'Copy account number' : undefined}
              onClick={() => void copyNumber(view.number)}
              className={inline
                ? 'absolute right-0 top-0 rounded-md p-1 text-slate-950 hover:bg-slate-100'
                : 'inline-flex items-center gap-1.5 rounded-xl border border-[#E4E4E4] bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50'}
            >
              {copyStatus === 'copied'
                ? <Check className={inline ? 'h-5 w-5 text-emerald-600' : 'h-3.5 w-3.5'} />
                : <Copy className={inline ? 'h-5 w-5' : 'h-3.5 w-3.5'} />}
              {inline
                ? copyStatus === 'copied' && <span role="status" className="sr-only">Copied</span>
                : copyStatus === 'copied' ? 'Copied' : 'Copy account number'}
            </button>
          </div>
          {copyStatus === 'failed' && <p role="status" className="mt-2 text-xs text-slate-700">Could not copy the account number.</p>}
        </div>
      ) : (
        <div className="space-y-4" aria-busy={busy}>
          <p role="status" className="text-sm text-slate-700">{accountMessages[view.kind]}</p>
          {canProvision && (
            <p className="text-sm text-slate-700">
              If a payment partner opens your account, continuing authorizes sharing your verified BVN or NIN and contact details with that partner.
            </p>
          )}
          {(canProvision || canRefresh) && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void fetchAccount(canProvision)}
              className="rounded-xl bg-[#24A0ED] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#1B8CD4] disabled:opacity-50"
            >
              {busy
                ? canProvision ? 'Setting up…' : 'Refreshing…'
                : canProvision
                  ? view.kind === 'missing' ? 'Set Up Salary Account' : 'Retry Setup'
                  : view.kind === 'load-error' ? 'Reload Account' : 'Refresh Status'}
            </button>
          )}
          {view.kind === 'kyc' && (
            <Link to="/kyc" onClick={onNavigate} className="text-sm font-semibold text-[#24A0ED] hover:underline">
              Complete KYC Verification
            </Link>
          )}
        </div>
      )}
    </>
  );
};

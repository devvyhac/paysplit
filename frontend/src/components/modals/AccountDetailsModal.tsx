import React, { useState } from 'react';
import { Check, Copy, Sparkles } from 'lucide-react';
import { useAppState } from '../../context/AppStateContext';
import { formatKobo, nairaToKobo } from '../../lib/money';
import { ModalShell } from './ModalShell';

interface AccountDetailsModalProps {
  open: boolean;
  onClose: () => void;
  onSuccessMessage?: (msg: string) => void;
}

export const AccountDetailsModal: React.FC<AccountDetailsModalProps> = ({
  open,
  onClose,
  onSuccessMessage,
}) => {
  const { state, simulateSalaryPayIn } = useAppState();
  const [copied, setCopied] = useState(false);
  const [amountInput, setAmountInput] = useState('850000');
  const [employerInput, setEmployerInput] = useState(state.user.employerName || 'Talent Nation');
  const [autoSplit, setAutoSplit] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(state.user.dvaAccountNumber);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Ignore clipboard failures in restricted environments
    }
  };

  const handleSimulate = (e: React.FormEvent) => {
    e.preventDefault();
    const kobo = nairaToKobo(amountInput);
    if (kobo <= 0) return;
    const res = simulateSalaryPayIn({
      amountKobo: kobo,
      employerName: employerInput,
      autoSplit,
    });
    const splitNote = res.splitPlan
      ? ` & auto-split ${formatKobo(res.splitPlan.totalAllocatedKobo)}`
      : '';
    onSuccessMessage?.(`Credited ${formatKobo(kobo)} from ${employerInput || 'Employer'}${splitNote}.`);
    onClose();
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title="Salary Account & Simulate Pay-In"
      subtitle="Dedicated Paystack Virtual Account (DVA) & sandbox salary trigger"
    >
      {/* Virtual Account Summary */}
      <div className="rounded-2xl border border-[#E4E4E4] bg-[#F8FBFF] p-4">
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-[11px] font-medium uppercase tracking-wider text-slate-500">Account Number</p>
            <p className="mt-1 text-2xl font-bold tracking-tight text-slate-900">
              {state.user.dvaAccountNumber}
            </p>
            <p className="mt-2 text-xs text-slate-600">
              <span className="font-medium text-slate-900">{state.user.dvaAccountName}</span> •{' '}
              {state.user.dvaBankName}
            </p>
          </div>
          <button
            type="button"
            onClick={handleCopy}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E4E4E4] bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            {copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
            {copied ? 'Copied' : 'Copy'}
          </button>
        </div>
      </div>

      {/* Simulate Salary Pay-In Form */}
      <form onSubmit={handleSimulate} className="mt-5 space-y-4">
        <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-[#24A0ED]">
          <Sparkles className="h-3.5 w-3.5" />
          Simulate Salary Pay-In (Sandbox Webhook)
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Employer / Sender *</label>
            <input
              type="text"
              required
              value={employerInput}
              onChange={(e) => setEmployerInput(e.target.value)}
              placeholder="e.g. Talent Nation"
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            />
          </div>
          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Salary Amount (₦) *</label>
            <input
              type="text"
              required
              value={amountInput}
              onChange={(e) => setAmountInput(e.target.value)}
              placeholder="850000"
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            />
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          {[250000, 500000, 850000, 1200000].map((preset) => (
            <button
              key={preset}
              type="button"
              onClick={() => setAmountInput(String(preset))}
              className="rounded-lg border border-[#E4E4E4] bg-white px-2.5 py-1 text-xs font-medium text-slate-600 hover:border-[#24A0ED] hover:text-[#24A0ED]"
            >
              ₦{preset.toLocaleString('en-NG')}
            </button>
          ))}
        </div>

        <label className="flex items-start gap-2.5 rounded-xl border border-slate-200 bg-slate-50/70 p-3 text-xs text-slate-700 cursor-pointer">
          <input
            type="checkbox"
            checked={autoSplit}
            onChange={(e) => setAutoSplit(e.target.checked)}
            disabled={state.user.kycStatus !== 'VERIFIED' || state.rules.length === 0}
            className="mt-0.5 rounded border-slate-300 text-[#24A0ED] focus:ring-[#24A0ED]"
          />
          <span>
            <strong className="font-medium text-slate-900">Auto-execute active split rules immediately</strong>
            <span className="block text-slate-500">
              {state.user.kycStatus !== 'VERIFIED'
                ? 'Requires KYC verification first (unverified funds stay in Salary Account).'
                : 'Simulates an instant charge.success webhook triggering your priority split rules.'}
            </span>
          </span>
        </label>

        <div className="flex items-center gap-3 pt-1">
          <button
            type="button"
            onClick={onClose}
            className="flex-1 rounded-xl border border-[#E4E4E4] bg-white py-2.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Cancel
          </button>
          <button
            type="submit"
            className="flex-1 rounded-xl bg-[#24A0ED] py-2.5 text-sm font-semibold text-white hover:bg-[#1B8CD4]"
          >
            Credit Salary Account
          </button>
        </div>
      </form>
    </ModalShell>
  );
};

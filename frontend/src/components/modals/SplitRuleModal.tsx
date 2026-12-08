import React, { useEffect, useState } from 'react';
import { Users, Wallet } from 'lucide-react';
import { useAppState } from '../../context/AppStateContext';
import { formatKobo, koboToNairaString, nairaToKobo } from '../../lib/money';
import { DestinationType, RuleType, SplitRule } from '../../types/paysplit';
import { ModalShell } from './ModalShell';

interface SplitRuleModalProps {
  open: boolean;
  onClose: () => void;
  editingRule?: SplitRule | null;
  presetWalletId?: string;
  presetBeneficiaryId?: string;
}

export const SplitRuleModal: React.FC<SplitRuleModalProps> = ({
  open,
  onClose,
  editingRule,
  presetWalletId,
  presetBeneficiaryId,
}) => {
  const { state, saveRule } = useAppState();
  const [name, setName] = useState('');
  const [priority, setPriority] = useState(1);
  const [destinationType, setDestinationType] = useState<DestinationType>('WALLET');
  const [targetWalletId, setTargetWalletId] = useState('');
  const [beneficiaryId, setBeneficiaryId] = useState('');
  const [ruleType, setRuleType] = useState<RuleType>('FIXED_KOBO');
  const [valueInput, setValueInput] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (editingRule) {
      setName(editingRule.name);
      setPriority(editingRule.priority);
      setDestinationType(editingRule.destinationType);
      setTargetWalletId(editingRule.targetWalletId ?? state.wallets[0]?.id ?? '');
      setBeneficiaryId(editingRule.beneficiaryId ?? state.beneficiaries[0]?.id ?? '');
      setRuleType(editingRule.ruleType);
      setValueInput(
        editingRule.ruleType === 'FIXED_KOBO'
          ? koboToNairaString(editingRule.value).replace(/,/g, '')
          : String(editingRule.value)
      );
    } else {
      const nextPriority =
        state.rules.length > 0 ? Math.max(...state.rules.map((r) => r.priority)) + 1 : 1;
      setName('');
      setPriority(nextPriority);
      if (presetBeneficiaryId) {
        setDestinationType('BENEFICIARY');
        setBeneficiaryId(presetBeneficiaryId);
        setTargetWalletId(state.wallets[0]?.id ?? '');
      } else {
        setDestinationType('WALLET');
        setTargetWalletId(presetWalletId ?? state.wallets[0]?.id ?? '');
        setBeneficiaryId(state.beneficiaries[0]?.id ?? '');
      }
      setRuleType('FIXED_KOBO');
      setValueInput('30000');
    }
    setError(null);
  }, [editingRule, open, presetWalletId, presetBeneficiaryId, state.wallets, state.beneficiaries, state.rules.length]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (!name.trim()) {
      setError('Rule name is required.');
      return;
    }
    if (destinationType === 'WALLET' && !targetWalletId) {
      setError('Please select or create a wallet first.');
      return;
    }
    if (destinationType === 'BENEFICIARY' && !beneficiaryId) {
      setError('Please select or add a beneficiary first.');
      return;
    }

    let finalValue = 0;
    if (ruleType === 'FIXED_KOBO') {
      finalValue = nairaToKobo(valueInput);
      if (finalValue <= 0) {
        setError('Fixed amount must be greater than ₦0.');
        return;
      }
    } else {
      const pct = Math.trunc(Number(valueInput));
      if (!Number.isFinite(pct) || pct <= 0 || pct > 100) {
        setError('Percentage must be a whole number between 1 and 100.');
        return;
      }
      finalValue = pct;
    }

    saveRule({
      id: editingRule?.id,
      name,
      priority: Math.max(1, priority),
      ruleType,
      value: finalValue,
      destinationType,
      targetWalletId: destinationType === 'WALLET' ? targetWalletId : undefined,
      beneficiaryId: destinationType === 'BENEFICIARY' ? beneficiaryId : undefined,
    });
    onClose();
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title={editingRule ? 'Edit Split Rule' : 'Create Split Rule'}
      subtitle="Priority 1 executes first. Percentages are computed from original salary inflow."
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div className="sm:col-span-2">
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Rule Name *</label>
            <input
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Rent Reserve or Mom Allowance"
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            />
          </div>
          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Priority</label>
            <input
              type="number"
              min={1}
              max={99}
              value={priority}
              onChange={(e) => setPriority(Number(e.target.value) || 1)}
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            />
          </div>
        </div>

        {/* Destination Type Cards matching dashboard-6.svg */}
        <div>
          <label className="mb-1.5 block text-xs font-medium text-slate-700">Destination Type *</label>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <button
              type="button"
              onClick={() => setDestinationType('WALLET')}
              className={`flex items-start gap-2.5 rounded-2xl border p-3 text-left transition ${
                destinationType === 'WALLET'
                  ? 'border-slate-900 bg-[#F8FBFF]'
                  : 'border-[#E4E4E4] bg-white hover:bg-slate-50'
              }`}
            >
              <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-700">
                <Wallet className="h-4 w-4" />
              </div>
              <div>
                <div className="text-xs font-semibold text-slate-900">Move to Wallet</div>
                <div className="text-[11px] text-slate-500">Internal savings bucket</div>
              </div>
            </button>

            <button
              type="button"
              onClick={() => setDestinationType('BENEFICIARY')}
              className={`flex items-start gap-2.5 rounded-2xl border p-3 text-left transition ${
                destinationType === 'BENEFICIARY'
                  ? 'border-slate-900 bg-[#F8FBFF]'
                  : 'border-[#E4E4E4] bg-white hover:bg-slate-50'
              }`}
            >
              <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-700">
                <Users className="h-4 w-4" />
              </div>
              <div>
                <div className="text-xs font-semibold text-slate-900">Send to Beneficiary</div>
                <div className="text-[11px] text-slate-500">External bank payout</div>
              </div>
            </button>
          </div>
        </div>

        {/* Destination Selector */}
        {destinationType === 'WALLET' ? (
          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Select Wallet *</label>
            <select
              value={targetWalletId}
              onChange={(e) => setTargetWalletId(e.target.value)}
              className="w-full rounded-xl border border-[#E4E4E4] bg-white px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            >
              {state.wallets.length === 0 ? (
                <option value="">No wallets available — create a wallet first</option>
              ) : (
                state.wallets.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name} (current bal: {formatKobo(w.balanceKobo)})
                  </option>
                ))
              )}
            </select>
          </div>
        ) : (
          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Select Beneficiary *</label>
            <select
              value={beneficiaryId}
              onChange={(e) => setBeneficiaryId(e.target.value)}
              className="w-full rounded-xl border border-[#E4E4E4] bg-white px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            >
              {state.beneficiaries.length === 0 ? (
                <option value="">No beneficiaries available — add one first</option>
              ) : (
                state.beneficiaries.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name} ({b.bankName})
                  </option>
                ))
              )}
            </select>
          </div>
        )}

        {/* Allocation Method & Value */}
        <div>
          <label className="mb-1.5 block text-xs font-medium text-slate-700">Allocation Method & Value *</label>
          <div className="mb-2 inline-flex rounded-xl border border-[#E4E4E4] bg-slate-50 p-1">
            <button
              type="button"
              onClick={() => setRuleType('FIXED_KOBO')}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                ruleType === 'FIXED_KOBO' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
              }`}
            >
              Fixed Amount (₦)
            </button>
            <button
              type="button"
              onClick={() => setRuleType('PERCENT_OF_SALARY')}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                ruleType === 'PERCENT_OF_SALARY' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
              }`}
            >
              Percentage (%)
            </button>
          </div>

          <input
            type="text"
            required
            value={valueInput}
            onChange={(e) => setValueInput(e.target.value)}
            placeholder={ruleType === 'FIXED_KOBO' ? 'e.g. 50000' : 'e.g. 20'}
            className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
          />
        </div>

        {error && (
          <div className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            {error}
          </div>
        )}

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
            {editingRule ? 'Save Rule' : 'Add Split Rule'}
          </button>
        </div>
      </form>
    </ModalShell>
  );
};

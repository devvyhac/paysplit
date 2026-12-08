import React, { useState } from 'react';
import { useAppState } from '../../context/AppStateContext';
import { formatKobo, nairaToKobo } from '../../lib/money';
import { Wallet } from '../../types/paysplit';
import { ModalShell } from './ModalShell';

interface MoveFundsModalProps {
  open: boolean;
  onClose: () => void;
  wallet: Wallet | null;
}

export const MoveFundsModal: React.FC<MoveFundsModalProps> = ({ open, onClose, wallet }) => {
  const { moveWalletToSalary } = useAppState();
  const [amountInput, setAmountInput] = useState('');
  const [error, setError] = useState<string | null>(null);

  if (!wallet) return null;

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    const kobo = nairaToKobo(amountInput);
    const res = moveWalletToSalary(wallet.id, kobo);
    if (!res.ok) {
      setError(res.error ?? 'Could not move funds');
      return;
    }
    setAmountInput('');
    onClose();
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title={`Move Funds from ${wallet.name}`}
      subtitle={`Available in wallet: ${formatKobo(wallet.balanceKobo)}`}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label className="mb-1.5 block text-xs font-medium text-slate-700">
            Amount to Move Back to Salary Account (₦) *
          </label>
          <input
            type="text"
            required
            value={amountInput}
            onChange={(e) => setAmountInput(e.target.value)}
            placeholder="e.g. 50000"
            className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
          />
          <button
            type="button"
            onClick={() => setAmountInput(String(Math.floor(wallet.balanceKobo / 100)))}
            className="mt-1.5 text-xs font-medium text-[#24A0ED] hover:underline"
          >
            Use max ({formatKobo(wallet.balanceKobo)})
          </button>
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
            Move to Salary Account
          </button>
        </div>
      </form>
    </ModalShell>
  );
};

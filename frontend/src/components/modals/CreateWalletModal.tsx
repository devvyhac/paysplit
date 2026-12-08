import React, { useEffect, useState } from 'react';
import { useAppState } from '../../context/AppStateContext';
import { koboToNairaString, nairaToKobo } from '../../lib/money';
import { Wallet, WalletColor } from '../../types/paysplit';
import { ModalShell } from './ModalShell';

interface CreateWalletModalProps {
  open: boolean;
  onClose: () => void;
  editingWallet?: Wallet | null;
}

const CATEGORIES = ['Emergency', 'Vacation', 'Investment', 'Rent & Housing', 'Education', 'Savings'];
const COLORS: { value: WalletColor; label: string; dotClass: string }[] = [
  { value: 'green', label: 'Green', dotClass: 'bg-emerald-500' },
  { value: 'red', label: 'Coral Red', dotClass: 'bg-rose-500' },
  { value: 'purple', label: 'Purple', dotClass: 'bg-violet-500' },
  { value: 'blue', label: 'Sky Blue', dotClass: 'bg-[#24A0ED]' },
  { value: 'amber', label: 'Amber', dotClass: 'bg-amber-500' },
];

export const CreateWalletModal: React.FC<CreateWalletModalProps> = ({ open, onClose, editingWallet }) => {
  const { createWallet, updateWallet } = useAppState();
  const [name, setName] = useState('');
  const [category, setCategory] = useState('Emergency');
  const [targetInput, setTargetInput] = useState('1500000');
  const [noTarget, setNoTarget] = useState(false);
  const [color, setColor] = useState<WalletColor>('green');

  useEffect(() => {
    if (editingWallet) {
      setName(editingWallet.name);
      setCategory(editingWallet.category);
      setNoTarget(editingWallet.targetKobo === null);
      setTargetInput(editingWallet.targetKobo ? koboToNairaString(editingWallet.targetKobo).replace(/,/g, '') : '');
      setColor(editingWallet.color);
    } else {
      setName('');
      setCategory('Emergency');
      setTargetInput('1500000');
      setNoTarget(false);
      setColor('green');
    }
  }, [editingWallet, open]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    const targetKobo = noTarget ? null : Math.max(0, nairaToKobo(targetInput)) || null;
    if (editingWallet) {
      updateWallet(editingWallet.id, { name, category, targetKobo, color });
    } else {
      createWallet({ name, category, targetKobo, color });
    }
    onClose();
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title={editingWallet ? 'Edit Wallet' : 'Create New Wallet'}
      subtitle="Organize automated salary allocations into dedicated savings buckets"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Wallet Name *</label>
            <input
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Children school fees"
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Select Category</label>
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="w-full rounded-xl border border-[#E4E4E4] bg-white px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            >
              {CATEGORIES.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Budget Target Amount (₦)</label>
            <input
              type="text"
              disabled={noTarget}
              value={noTarget ? '' : targetInput}
              onChange={(e) => setTargetInput(e.target.value)}
              placeholder="e.g. 1500000"
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 disabled:bg-slate-100 disabled:text-slate-400 focus:border-[#24A0ED] focus:outline-none"
            />
            <label className="mt-2 flex items-center gap-2 text-xs text-slate-600 cursor-pointer">
              <input
                type="checkbox"
                checked={noTarget}
                onChange={(e) => setNoTarget(e.target.checked)}
                className="rounded border-slate-300 text-[#24A0ED]"
              />
              No Targeted Amount
            </label>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Accent Color</label>
            <div className="grid grid-cols-5 gap-2 pt-1">
              {COLORS.map((c) => (
                <button
                  key={c.value}
                  type="button"
                  title={c.label}
                  onClick={() => setColor(c.value)}
                  className={`flex h-10 items-center justify-center rounded-xl border transition ${
                    color === c.value
                      ? 'border-[#24A0ED] bg-[#F4F9FF] ring-2 ring-[#24A0ED]/20'
                      : 'border-[#E4E4E4] bg-white hover:bg-slate-50'
                  }`}
                >
                  <span className={`h-4 w-4 rounded-full ${c.dotClass}`} />
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-3 pt-2">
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
            {editingWallet ? 'Save Wallet' : 'Create Wallet'}
          </button>
        </div>
      </form>
    </ModalShell>
  );
};

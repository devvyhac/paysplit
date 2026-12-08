import React, { useEffect, useState } from 'react';
import { useAppState } from '../../context/AppStateContext';
import { Beneficiary } from '../../types/paysplit';
import { ModalShell } from './ModalShell';

interface AddBeneficiaryModalProps {
  open: boolean;
  onClose: () => void;
  editingBeneficiary?: Beneficiary | null;
}

const BANKS = [
  'GTBank PLC',
  'Zenith Bank PLC',
  'Access Bank PLC',
  'UBA PLC',
  'First Bank of Nigeria',
  'Providus Bank',
  'Kuda Microfinance Bank',
  'OPay Digital Services',
];

const CATEGORIES = ['Family Support', 'Rent & Housing', 'Food & Drinks', 'Utilities', 'Loan / Mortgage', 'Other'];

export const AddBeneficiaryModal: React.FC<AddBeneficiaryModalProps> = ({
  open,
  onClose,
  editingBeneficiary,
}) => {
  const { createBeneficiary, updateBeneficiary } = useAppState();
  const [name, setName] = useState('');
  const [bankName, setBankName] = useState(BANKS[0]);
  const [accountNumber, setAccountNumber] = useState('');
  const [category, setCategory] = useState(CATEGORIES[0]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (editingBeneficiary) {
      setName(editingBeneficiary.name);
      setBankName(editingBeneficiary.bankName);
      setAccountNumber(editingBeneficiary.accountNumber);
      setCategory(editingBeneficiary.category);
    } else {
      setName('');
      setBankName(BANKS[0]);
      setAccountNumber('');
      setCategory(CATEGORIES[0]);
    }
    setError(null);
  }, [editingBeneficiary, open]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const cleanedAcct = accountNumber.replace(/\D/g, '');
    if (cleanedAcct.length !== 10) {
      setError('Nigerian NUBAN account number must be 10 digits.');
      return;
    }
    if (!name.trim()) return;

    if (editingBeneficiary) {
      updateBeneficiary(editingBeneficiary.id, {
        name: name.trim(),
        bankName,
        accountNumber: cleanedAcct,
        category,
      });
    } else {
      createBeneficiary({
        name: name.trim(),
        bankName,
        accountNumber: cleanedAcct,
        category,
      });
    }
    onClose();
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title={editingBeneficiary ? 'Edit Beneficiary' : 'Add Beneficiary'}
      subtitle="Add an external Nigerian bank recipient for automated payouts"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label className="mb-1.5 block text-xs font-medium text-slate-700">Recipient / Entity Name *</label>
          <input
            type="text"
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. Mrs. Funke Adebayo"
            className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
          />
        </div>

        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Bank Name *</label>
            <select
              value={bankName}
              onChange={(e) => setBankName(e.target.value)}
              className="w-full rounded-xl border border-[#E4E4E4] bg-white px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            >
              {BANKS.map((b) => (
                <option key={b} value={b}>
                  {b}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Account Number (10-digit NUBAN) *</label>
            <input
              type="text"
              required
              maxLength={10}
              value={accountNumber}
              onChange={(e) => setAccountNumber(e.target.value.replace(/\D/g, ''))}
              placeholder="0123456789"
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            />
          </div>
        </div>

        <div>
          <label className="mb-1.5 block text-xs font-medium text-slate-700">Category</label>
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
            {editingBeneficiary ? 'Save Changes' : 'Add Beneficiary'}
          </button>
        </div>
      </form>
    </ModalShell>
  );
};

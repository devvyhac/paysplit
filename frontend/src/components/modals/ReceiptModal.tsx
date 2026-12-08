import React from 'react';
import { CheckCircle2, Copy, Printer, XCircle } from 'lucide-react';
import { formatDateTimeBadge, formatKobo } from '../../lib/money';
import { LedgerTransaction } from '../../types/paysplit';
import { ModalShell } from './ModalShell';

interface ReceiptModalProps {
  open: boolean;
  onClose: () => void;
  transaction: LedgerTransaction | null;
}

export const ReceiptModal: React.FC<ReceiptModalProps> = ({ open, onClose, transaction }) => {
  if (!transaction) return null;

  const isSuccess = transaction.status === 'Success';
  const copyRef = async () => {
    try {
      await navigator.clipboard.writeText(transaction.reference);
    } catch {
      // ignore
    }
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title="Transaction Receipt"
      subtitle="Double-entry ledger confirmation record"
      maxWidthClass="max-w-md"
    >
      <div className="space-y-4">
        <div className="rounded-2xl border border-[#E4E4E4] bg-[#F8FBFF] p-5 text-center">
          <div className="mx-auto mb-2 flex h-11 w-11 items-center justify-center rounded-full bg-white shadow-sm">
            {isSuccess ? (
              <CheckCircle2 className="h-6 w-6 text-emerald-500" />
            ) : (
              <XCircle className="h-6 w-6 text-amber-500" />
            )}
          </div>
          <p className="text-xs font-medium text-slate-500">{transaction.destinationLabel}</p>
          <p
            className={`mt-1 text-2xl font-bold ${
              transaction.signedDisplayKobo > 0 ? 'text-emerald-600' : 'text-slate-900'
            }`}
          >
            {formatKobo(transaction.signedDisplayKobo, { showPlus: true })}
          </p>
          <span
            className={`mt-2 inline-block rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
              isSuccess ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'
            }`}
          >
            {transaction.status}
          </span>
        </div>

        <div className="divide-y divide-slate-100 rounded-2xl border border-[#E4E4E4] bg-white px-4 text-xs">
          <div className="flex items-center justify-between py-3">
            <span className="text-slate-500">Reference</span>
            <button
              type="button"
              onClick={copyRef}
              className="inline-flex items-center gap-1.5 font-mono font-medium text-slate-900 hover:text-[#24A0ED]"
            >
              {transaction.reference}
              <Copy className="h-3 w-3 text-slate-400" />
            </button>
          </div>
          <div className="flex items-center justify-between py-3">
            <span className="text-slate-500">Category</span>
            <span className="font-medium text-slate-900">{transaction.category}</span>
          </div>
          <div className="flex items-center justify-between py-3">
            <span className="text-slate-500">Entry Type</span>
            <span className="font-medium text-slate-900">{transaction.kind.replace(/_/g, ' ')}</span>
          </div>
          <div className="flex items-center justify-between py-3">
            <span className="text-slate-500">Date & Time</span>
            <span className="font-medium text-slate-900">{formatDateTimeBadge(transaction.dateIso)}</span>
          </div>
          {transaction.note && (
            <div className="py-3">
              <span className="block text-slate-500">Ledger Memo</span>
              <span className="mt-1 block font-medium text-slate-800">{transaction.note}</span>
            </div>
          )}
        </div>

        <div className="flex gap-3">
          <button
            type="button"
            onClick={() => window.print()}
            className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl border border-[#E4E4E4] bg-white py-2.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            <Printer className="h-4 w-4" />
            Print Receipt
          </button>
          <button
            type="button"
            onClick={onClose}
            className="flex-1 rounded-xl bg-[#24A0ED] py-2.5 text-sm font-semibold text-white hover:bg-[#1B8CD4]"
          >
            Done
          </button>
        </div>
      </div>
    </ModalShell>
  );
};

import React, { useMemo, useState } from 'react';
import { ArrowLeft, Pencil, RefreshCw } from 'lucide-react';
import { useNavigate, useParams } from 'react-router-dom';
import { PageHeader } from '../components/layout/PageHeader';
import { AddBeneficiaryModal } from '../components/modals/AddBeneficiaryModal';
import { ReceiptModal } from '../components/modals/ReceiptModal';
import { SplitRuleModal } from '../components/modals/SplitRuleModal';
import { useAppState } from '../context/AppStateContext';
import { formatDateTimeBadge, formatKobo, maskAccountNumber } from '../lib/money';
import { LedgerTransaction } from '../types/paysplit';

export const BeneficiaryDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const { state } = useAppState();

  const beneficiary = state.beneficiaries.find((b) => b.id === id);
  const linkedRule = state.rules.find((r) => r.beneficiaryId === id);

  const [editOpen, setEditOpen] = useState(false);
  const [ruleOpen, setRuleOpen] = useState(false);
  const [selectedTx, setSelectedTx] = useState<LedgerTransaction | null>(null);

  const txs = useMemo(
    () => state.transactions.filter((t) => t.beneficiaryId === id),
    [state.transactions, id]
  );

  if (!beneficiary) {
    return (
      <main className="mx-auto max-w-[1320px] px-4 py-10 sm:px-6 text-center">
        <p className="text-sm font-semibold text-slate-800">Beneficiary not found</p>
        <button
          type="button"
          onClick={() => navigate('/destinations?tab=beneficiary')}
          className="mt-3 rounded-xl bg-[#24A0ED] px-4 py-2 text-xs font-semibold text-white"
        >
          Back to Beneficiaries
        </button>
      </main>
    );
  }

  return (
    <main className="mx-auto max-w-[1320px] px-4 py-6 sm:px-6">
      <PageHeader
        title="Destinations"
        breadcrumbs={[
          { label: 'Dashboard', to: '/dashboard' },
          { label: 'Beneficiaries', to: '/destinations?tab=beneficiary' },
          { label: beneficiary.name },
        ]}
      />

      <div className="space-y-5 rounded-3xl border border-[#E4E4E4] bg-white p-5 shadow-card">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <button
            type="button"
            onClick={() => navigate('/destinations?tab=beneficiary')}
            className="inline-flex items-center gap-2 text-lg font-semibold text-slate-900 hover:text-[#24A0ED]"
          >
            <ArrowLeft className="h-4 w-4" />
            {beneficiary.name}
          </button>

          <button
            type="button"
            onClick={() => setEditOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E4E4E4] bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Pencil className="h-3.5 w-3.5" />
            Edit Beneficiary
          </button>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div className="ice-card rounded-2xl p-5">
            <p className="text-xs text-slate-600">Bank & Account</p>
            <p className="mt-2 text-lg font-bold text-slate-900">{beneficiary.bankName}</p>
            <p className="mt-1 font-mono text-xs text-slate-500">
              {maskAccountNumber(beneficiary.accountNumber)}
            </p>
          </div>
          <div className="ice-card rounded-2xl p-5">
            <p className="text-xs text-slate-600">Total Disbursed</p>
            <p className="mt-2 text-2xl font-bold text-slate-900">{formatKobo(beneficiary.totalSentKobo)}</p>
            <p className="mt-1 text-xs text-slate-500">Category: {beneficiary.category}</p>
          </div>
          <div className="ice-card rounded-2xl p-5">
            <p className="text-xs text-slate-600">Linked Split Rule</p>
            <p className="mt-2 text-base font-bold text-slate-900">
              {linkedRule
                ? linkedRule.ruleType === 'PERCENT_OF_SALARY'
                  ? `${linkedRule.value}% (${linkedRule.name})`
                  : `${formatKobo(linkedRule.value)} (${linkedRule.name})`
                : 'No rule attached'}
            </p>
            <button
              type="button"
              onClick={() => setRuleOpen(true)}
              className="mt-2 inline-flex items-center gap-1 text-xs font-semibold text-[#24A0ED] hover:underline"
            >
              <RefreshCw className="h-3 w-3" />
              {linkedRule ? 'Reconfigure Rule' : 'Attach Rule'}
            </button>
          </div>
        </div>

        <div className="rounded-2xl border border-[#E4E4E4] bg-white p-4">
          <h3 className="mb-3 text-sm font-semibold text-slate-900">Payout History</h3>
          {txs.length === 0 ? (
            <p className="py-10 text-center text-xs text-slate-500">No payouts sent to this beneficiary yet.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-100 text-[11px] font-medium text-slate-400">
                    <th className="py-2.5 pr-3">Reference</th>
                    <th className="py-2.5 px-3">Date</th>
                    <th className="py-2.5 px-3">Status</th>
                    <th className="py-2.5 pl-3 text-right">Amount</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {txs.map((tx) => (
                    <tr key={tx.id} onClick={() => setSelectedTx(tx)} className="cursor-pointer hover:bg-slate-50">
                      <td className="py-3 pr-3 font-mono text-[11px] text-slate-600">{tx.reference}</td>
                      <td className="py-3 px-3 text-slate-500">{formatDateTimeBadge(tx.dateIso)}</td>
                      <td className="py-3 px-3">
                        <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
                          {tx.status}
                        </span>
                      </td>
                      <td className="py-3 pl-3 text-right font-semibold text-rose-600">
                        {formatKobo(tx.signedDisplayKobo, { showPlus: true })}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      <AddBeneficiaryModal
        open={editOpen}
        onClose={() => setEditOpen(false)}
        editingBeneficiary={beneficiary}
      />
      <SplitRuleModal
        open={ruleOpen}
        onClose={() => setRuleOpen(false)}
        editingRule={linkedRule ?? null}
        presetBeneficiaryId={beneficiary.id}
      />
      <ReceiptModal open={!!selectedTx} onClose={() => setSelectedTx(null)} transaction={selectedTx} />
    </main>
  );
};

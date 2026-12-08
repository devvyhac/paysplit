import React, { useMemo, useState } from 'react';
import { ChevronLeft, ChevronRight, Search, Upload } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import { PageHeader } from '../components/layout/PageHeader';
import { ReceiptModal } from '../components/modals/ReceiptModal';
import { useAppState } from '../context/AppStateContext';
import { exportTransactionsCsv } from '../lib/csvExport';
import { formatDateTimeBadge, formatKobo } from '../lib/money';
import { LedgerTransaction } from '../types/paysplit';

const PAGE_SIZE = 8;

export const TransactionsPage: React.FC = () => {
  const { state } = useAppState();
  const [searchParams] = useSearchParams();
  const [filter, setFilter] = useState<'ALL' | 'WALLET' | 'BENEFICIARY'>('ALL');
  const [search, setSearch] = useState(searchParams.get('q') ?? '');
  const [page, setPage] = useState(1);
  const [selectedTx, setSelectedTx] = useState<LedgerTransaction | null>(null);

  const filtered = useMemo(() => {
    return state.transactions
      .filter((tx) => {
        if (filter === 'WALLET') return tx.kind === 'WALLET_SPLIT' || tx.kind === 'WALLET_TO_SALARY';
        if (filter === 'BENEFICIARY') return tx.kind === 'BENEFICIARY_PAYOUT';
        return true;
      })
      .filter((tx) => {
        if (!search.trim()) return true;
        const q = search.toLowerCase();
        return (
          tx.reference.toLowerCase().includes(q) ||
          tx.destinationLabel.toLowerCase().includes(q) ||
          tx.category.toLowerCase().includes(q)
        );
      });
  }, [state.transactions, filter, search]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const rows = filtered.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

  return (
    <main className="mx-auto max-w-[1320px] px-4 py-6 sm:px-6">
      <PageHeader
        title="Transactions"
        breadcrumbs={[{ label: 'Dashboard', to: '/dashboard' }, { label: 'Transactions' }]}
        actions={
          <button
            type="button"
            onClick={() => exportTransactionsCsv(filtered)}
            className="inline-flex items-center gap-2 rounded-xl bg-[#24A0ED] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
          >
            <Upload className="h-3.5 w-3.5" />
            Export Statement CSV
          </button>
        }
      />

      <div className="rounded-2xl border border-[#E4E4E4] bg-white p-5 shadow-card">
        <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <h2 className="text-sm font-semibold text-slate-900">Transaction & Splits History</h2>

          <div className="flex flex-wrap items-center gap-2.5">
            <div className="relative">
              <Search className="absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-400" />
              <input
                type="text"
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(1);
                }}
                placeholder="Search"
                className="w-44 rounded-xl border border-[#E4E4E4] py-1.5 pl-8 pr-3 text-xs focus:border-[#24A0ED] focus:outline-none"
              />
            </div>

            <div className="inline-flex rounded-xl border border-[#E4E4E4] bg-slate-50 p-0.5 text-xs">
              {(
                [
                  { id: 'ALL', label: 'All' },
                  { id: 'WALLET', label: 'Wallet' },
                  { id: 'BENEFICIARY', label: 'Beneficiary' },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => {
                    setFilter(tab.id);
                    setPage(1);
                  }}
                  className={`rounded-lg px-3 py-1 font-medium transition ${
                    filter === tab.id ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {rows.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-200 py-14 text-center">
            <p className="text-sm font-semibold text-slate-800">No matching transactions</p>
            <p className="mt-1 text-xs text-slate-500">Try clearing your filter or simulate a salary pay-in.</p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-100 text-[11px] font-medium text-slate-400">
                  <th className="py-2.5 pr-3">Reference</th>
                  <th className="py-2.5 px-3">Destination</th>
                  <th className="py-2.5 px-3">Category</th>
                  <th className="py-2.5 px-3">Date</th>
                  <th className="py-2.5 px-3">Status</th>
                  <th className="py-2.5 pl-3 text-right">Amount</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {rows.map((tx) => (
                  <tr
                    key={tx.id}
                    onClick={() => setSelectedTx(tx)}
                    className="cursor-pointer transition hover:bg-slate-50/80"
                  >
                    <td className="py-3.5 pr-3 font-mono text-[11px] text-slate-600">{tx.reference}</td>
                    <td className="py-3.5 px-3 font-medium text-slate-900">{tx.destinationLabel}</td>
                    <td className="py-3.5 px-3">
                      <span className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-600">
                        {tx.category}
                      </span>
                    </td>
                    <td className="py-3.5 px-3 text-slate-500">{formatDateTimeBadge(tx.dateIso)}</td>
                    <td className="py-3.5 px-3">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                          tx.status === 'Success'
                            ? 'bg-emerald-50 text-emerald-700'
                            : tx.status === 'Skipped'
                            ? 'bg-amber-50 text-amber-700'
                            : 'bg-rose-50 text-rose-700'
                        }`}
                      >
                        {tx.status}
                      </span>
                    </td>
                    <td
                      className={`py-3.5 pl-3 text-right font-semibold ${
                        tx.signedDisplayKobo > 0
                          ? 'text-emerald-600'
                          : tx.kind === 'BENEFICIARY_PAYOUT'
                          ? 'text-rose-600'
                          : 'text-[#24A0ED]'
                      }`}
                    >
                      {formatKobo(tx.signedDisplayKobo, { showPlus: true })}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3 text-xs text-slate-500">
          <span>
            Showing {rows.length} of {filtered.length} activity entries
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={safePage <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="flex h-7 w-7 items-center justify-center rounded-full border border-[#E4E4E4] disabled:opacity-40"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
            </button>
            {Array.from({ length: totalPages }, (_, i) => i + 1).map((p) => (
              <button
                key={p}
                type="button"
                onClick={() => setPage(p)}
                className={`flex h-7 w-7 items-center justify-center rounded-full text-xs font-medium ${
                  p === safePage ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-100'
                }`}
              >
                {p}
              </button>
            ))}
            <button
              type="button"
              disabled={safePage >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              className="flex h-7 w-7 items-center justify-center rounded-full border border-[#E4E4E4] disabled:opacity-40"
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      <ReceiptModal open={!!selectedTx} onClose={() => setSelectedTx(null)} transaction={selectedTx} />
    </main>
  );
};

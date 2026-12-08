import React, { useMemo, useState } from 'react';
import { ArrowLeft, ArrowLeftRight, Pencil, RefreshCw, Search } from 'lucide-react';
import { useNavigate, useParams } from 'react-router-dom';
import { PageHeader } from '../components/layout/PageHeader';
import { CreateWalletModal } from '../components/modals/CreateWalletModal';
import { MoveFundsModal } from '../components/modals/MoveFundsModal';
import { ReceiptModal } from '../components/modals/ReceiptModal';
import { SplitRuleModal } from '../components/modals/SplitRuleModal';
import { useAppState } from '../context/AppStateContext';
import { formatDateShort, formatDateTimeBadge, formatKobo } from '../lib/money';
import { LedgerTransaction } from '../types/paysplit';

export const WalletDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const { state } = useAppState();

  const wallet = state.wallets.find((w) => w.id === id);
  const linkedRule = state.rules.find((r) => r.targetWalletId === id);

  const [editOpen, setEditOpen] = useState(false);
  const [moveOpen, setMoveOpen] = useState(false);
  const [ruleModalOpen, setRuleModalOpen] = useState(false);
  const [filter, setFilter] = useState<'ALL' | 'ALLOCATED' | 'MOVED'>('ALL');
  const [search, setSearch] = useState('');
  const [selectedTx, setSelectedTx] = useState<LedgerTransaction | null>(null);

  const walletTxs = useMemo(() => {
    return state.transactions
      .filter((t) => t.walletId === id)
      .filter((t) => {
        if (filter === 'ALLOCATED') return t.kind === 'WALLET_SPLIT';
        if (filter === 'MOVED') return t.kind === 'WALLET_TO_SALARY';
        return true;
      })
      .filter((t) => {
        if (!search.trim()) return true;
        const q = search.toLowerCase();
        return t.reference.toLowerCase().includes(q) || t.destinationLabel.toLowerCase().includes(q);
      });
  }, [state.transactions, id, filter, search]);

  if (!wallet) {
    return (
      <main className="mx-auto max-w-[1320px] px-4 py-10 sm:px-6 text-center">
        <p className="text-sm font-semibold text-slate-800">Wallet not found</p>
        <button
          type="button"
          onClick={() => navigate('/destinations')}
          className="mt-3 rounded-xl bg-[#24A0ED] px-4 py-2 text-xs font-semibold text-white"
        >
          Back to Destinations
        </button>
      </main>
    );
  }

  const pct =
    wallet.targetKobo && wallet.targetKobo > 0
      ? Math.min(100, Math.round((wallet.balanceKobo * 100) / wallet.targetKobo))
      : 100;

  return (
    <main className="mx-auto max-w-[1320px] px-4 py-6 sm:px-6">
      <PageHeader
        title="Destinations"
        breadcrumbs={[
          { label: 'Dashboard', to: '/dashboard' },
          { label: 'Destinations', to: '/destinations' },
          { label: wallet.name },
        ]}
      />

      <div className="space-y-5 rounded-3xl border border-[#E4E4E4] bg-white p-5 shadow-card">
        {/* Top bar matching Destinations-1.svg */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <button
            type="button"
            onClick={() => navigate('/destinations')}
            className="inline-flex items-center gap-2 text-lg font-semibold text-slate-900 hover:text-[#24A0ED]"
          >
            <ArrowLeft className="h-4 w-4" />
            {wallet.name}
          </button>

          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={() => setEditOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-[#E4E4E4] bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <Pencil className="h-3.5 w-3.5" />
              Edit Wallet
            </button>
            <button
              type="button"
              onClick={() => setMoveOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#24A0ED] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
            >
              <ArrowLeftRight className="h-3.5 w-3.5" />
              Move
            </button>
          </div>
        </div>

        {/* 4 KPI cards */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div className="ice-card rounded-2xl p-5">
            <p className="text-xs font-medium text-slate-600">Available Balance</p>
            <p className="mt-3 text-2xl font-bold text-slate-900">{formatKobo(wallet.balanceKobo)}</p>
            <p className="mt-2 text-xs text-slate-500">Available in wallet</p>
          </div>

          <div className="ice-card rounded-2xl p-5">
            <p className="text-xs font-medium text-slate-600">Total Allocated</p>
            <p className="mt-3 text-2xl font-bold text-slate-900">{formatKobo(wallet.totalAllocatedKobo)}</p>
            <p className="mt-2 text-xs text-slate-500">Cumulative salary split</p>
          </div>

          <div className="ice-card rounded-2xl p-5">
            <p className="text-xs font-medium text-slate-600">Total Moved back</p>
            <p className="mt-3 text-2xl font-bold text-slate-900">{formatKobo(wallet.totalMovedBackKobo)}</p>
            <p className="mt-2 text-xs text-slate-500">Transferred to main salary</p>
          </div>

          <div className="ice-card rounded-2xl p-5">
            <p className="text-xs font-medium text-slate-600">Goal Progress Target</p>
            <div className="mt-4 flex items-center justify-between text-xs">
              <span className="text-slate-500">
                Target: {wallet.targetKobo ? formatKobo(wallet.targetKobo) : 'None'}
              </span>
              <span className="font-semibold text-slate-900">{pct}%</span>
            </div>
            <div className="mt-2 h-2.5 w-full overflow-hidden rounded-full bg-slate-200/80">
              <div className="striped-progress h-full rounded-full bg-slate-900" style={{ width: `${pct}%` }} />
            </div>
          </div>
        </div>

        {/* Linked Rule */}
        <div>
          <h3 className="mb-2 text-sm font-semibold text-slate-900">Linked Rule</h3>
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#E4E4E4] bg-white p-4">
            <div>
              <p className="text-xs text-slate-500">Allocation Method/Value</p>
              <p className="mt-1 text-base font-bold text-slate-900">
                {linkedRule
                  ? linkedRule.ruleType === 'PERCENT_OF_SALARY'
                    ? `${linkedRule.value}% (${linkedRule.name})`
                    : `${formatKobo(linkedRule.value)} (${linkedRule.name})`
                  : 'No split rule linked yet'}
              </p>
            </div>
            <div className="flex items-center gap-3">
              {linkedRule && (
                <span className="text-xs text-slate-400">
                  Last Modified: {formatDateShort(linkedRule.updatedAt)}
                </span>
              )}
              <button
                type="button"
                onClick={() => setRuleModalOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#24A0ED] bg-[#F4F9FF] px-3.5 py-2 text-xs font-semibold text-[#24A0ED] hover:bg-[#E7F3FF]"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                {linkedRule ? 'Reconfigure Rule' : 'Attach Split Rule'}
              </button>
            </div>
          </div>
        </div>

        {/* Wallet Transaction History */}
        <div className="rounded-2xl border border-[#E4E4E4] bg-white p-4">
          <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <h3 className="text-sm font-semibold text-slate-900">Wallet Transaction History</h3>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <Search className="absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-400" />
                <input
                  type="text"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search"
                  className="w-40 rounded-xl border border-[#E4E4E4] py-1.5 pl-8 pr-3 text-xs focus:border-[#24A0ED] focus:outline-none"
                />
              </div>
              <div className="inline-flex rounded-xl border border-[#E4E4E4] bg-slate-50 p-0.5 text-xs">
                {(
                  [
                    { id: 'ALL', label: 'All' },
                    { id: 'ALLOCATED', label: 'Allocated' },
                    { id: 'MOVED', label: 'Moved' },
                  ] as const
                ).map((f) => (
                  <button
                    key={f.id}
                    type="button"
                    onClick={() => setFilter(f.id)}
                    className={`rounded-lg px-2.5 py-1 font-medium ${
                      filter === f.id ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
                    }`}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {walletTxs.length === 0 ? (
            <p className="py-10 text-center text-xs text-slate-500">No transactions for this wallet yet.</p>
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
                  {walletTxs.map((tx) => (
                    <tr key={tx.id} onClick={() => setSelectedTx(tx)} className="cursor-pointer hover:bg-slate-50">
                      <td className="py-3 pr-3 font-mono text-[11px] text-slate-600">{tx.reference}</td>
                      <td className="py-3 px-3 font-medium text-slate-900">{tx.destinationLabel}</td>
                      <td className="py-3 px-3">
                        <span className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-600">
                          {tx.category}
                        </span>
                      </td>
                      <td className="py-3 px-3 text-slate-500">{formatDateTimeBadge(tx.dateIso)}</td>
                      <td className="py-3 px-3">
                        <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
                          {tx.status}
                        </span>
                      </td>
                      <td
                        className={`py-3 pl-3 text-right font-semibold ${
                          tx.kind === 'WALLET_TO_SALARY' ? 'text-emerald-600' : 'text-[#24A0ED]'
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
        </div>
      </div>

      <CreateWalletModal open={editOpen} onClose={() => setEditOpen(false)} editingWallet={wallet} />
      <MoveFundsModal open={moveOpen} onClose={() => setMoveOpen(false)} wallet={wallet} />
      <SplitRuleModal
        open={ruleModalOpen}
        onClose={() => setRuleModalOpen(false)}
        editingRule={linkedRule ?? null}
        presetWalletId={wallet.id}
      />
      <ReceiptModal open={!!selectedTx} onClose={() => setSelectedTx(null)} transaction={selectedTx} />
    </main>
  );
};

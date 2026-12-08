import React, { useMemo, useState } from 'react';
import { Eye, Pencil, Plus, Search, Trash2 } from 'lucide-react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { PageHeader } from '../components/layout/PageHeader';
import { AddBeneficiaryModal } from '../components/modals/AddBeneficiaryModal';
import { CreateWalletModal } from '../components/modals/CreateWalletModal';
import { ReceiptModal } from '../components/modals/ReceiptModal';
import { WalletGoalCard } from '../components/WalletCardTile';
import { useAppState } from '../context/AppStateContext';
import { formatDateTimeBadge, formatKobo, maskAccountNumber } from '../lib/money';
import { Beneficiary, LedgerTransaction } from '../types/paysplit';

export const DestinationsPage: React.FC = () => {
  const { state, deleteBeneficiary } = useAppState();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();

  const initialTab = searchParams.get('tab') === 'beneficiary' ? 'beneficiary' : 'wallets';
  const [tab, setTab] = useState<'wallets' | 'beneficiary'>(initialTab);
  const [walletFlowFilter, setWalletFlowFilter] = useState<'ALL' | 'IN' | 'OUT'>('ALL');
  const [benStatusFilter, setBenStatusFilter] = useState<'ALL' | 'ACTIVE' | 'PAUSED'>('ALL');
  const [search, setSearch] = useState('');

  const [createWalletOpen, setCreateWalletOpen] = useState(false);
  const [addBenOpen, setAddBenOpen] = useState(false);
  const [editingBen, setEditingBen] = useState<Beneficiary | null>(null);
  const [selectedTx, setSelectedTx] = useState<LedgerTransaction | null>(null);

  const switchTab = (next: 'wallets' | 'beneficiary') => {
    setTab(next);
    setSearchParams(next === 'beneficiary' ? { tab: 'beneficiary' } : {});
  };

  const walletTransactions = useMemo(() => {
    return state.transactions
      .filter((t) => t.kind === 'WALLET_SPLIT' || t.kind === 'WALLET_TO_SALARY')
      .filter((t) => {
        if (walletFlowFilter === 'IN') return t.kind === 'WALLET_SPLIT';
        if (walletFlowFilter === 'OUT') return t.kind === 'WALLET_TO_SALARY';
        return true;
      })
      .filter((t) => {
        if (!search.trim()) return true;
        const q = search.toLowerCase();
        return t.destinationLabel.toLowerCase().includes(q) || t.reference.toLowerCase().includes(q);
      });
  }, [state.transactions, walletFlowFilter, search]);

  const filteredBeneficiaries = useMemo(() => {
    return state.beneficiaries
      .filter((b) => (benStatusFilter === 'ALL' ? true : b.status === benStatusFilter))
      .filter((b) => {
        if (!search.trim()) return true;
        const q = search.toLowerCase();
        return (
          b.name.toLowerCase().includes(q) ||
          b.bankName.toLowerCase().includes(q) ||
          b.category.toLowerCase().includes(q)
        );
      });
  }, [state.beneficiaries, benStatusFilter, search]);

  return (
    <main className="mx-auto max-w-[1320px] px-4 py-6 sm:px-6">
      <PageHeader
        title="Destinations"
        breadcrumbs={[{ label: 'Dashboard', to: '/dashboard' }, { label: 'Destinations' }]}
      />

      <div className="rounded-3xl border border-[#E4E4E4] bg-white p-5 shadow-card">
        {/* Top Tab Strip + Primary CTA */}
        <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex rounded-xl border border-[#E4E4E4] bg-slate-50 p-1 text-xs">
            <button
              type="button"
              onClick={() => switchTab('wallets')}
              className={`rounded-lg px-4 py-1.5 font-semibold transition ${
                tab === 'wallets' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
              }`}
            >
              Wallets
            </button>
            <button
              type="button"
              onClick={() => switchTab('beneficiary')}
              className={`rounded-lg px-4 py-1.5 font-semibold transition ${
                tab === 'beneficiary' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
              }`}
            >
              Beneficiary
            </button>
          </div>

          {tab === 'wallets' ? (
            <button
              type="button"
              onClick={() => setCreateWalletOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#24A0ED] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
            >
              <Plus className="h-3.5 w-3.5" />
              Create Wallet
            </button>
          ) : (
            <button
              type="button"
              onClick={() => {
                setEditingBen(null);
                setAddBenOpen(true);
              }}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#24A0ED] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
            >
              <Plus className="h-3.5 w-3.5" />
              Add beneficiary
            </button>
          )}
        </div>

        {tab === 'wallets' ? (
          <div className="space-y-6">
            {state.wallets.length === 0 ? (
              <div className="rounded-2xl border border-dashed border-slate-200 py-14 text-center">
                <p className="text-sm font-semibold text-slate-800">No wallets created yet</p>
                <p className="mt-1 text-xs text-slate-500">
                  Create your first savings wallet to start routing salary splits.
                </p>
                <button
                  type="button"
                  onClick={() => setCreateWalletOpen(true)}
                  className="mt-4 rounded-xl bg-[#24A0ED] px-4 py-2 text-xs font-semibold text-white"
                >
                  Create Wallet
                </button>
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                {state.wallets.map((w) => (
                  <WalletGoalCard
                    key={w.id}
                    wallet={w}
                    onView={() => navigate(`/destinations/wallet/${w.id}`)}
                  />
                ))}
              </div>
            )}

            {/* All Wallet Activity */}
            <div className="rounded-2xl border border-[#E4E4E4] bg-white p-4">
              <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <h3 className="text-sm font-semibold text-slate-900">All Wallet Activity</h3>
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
                        { id: 'IN', label: 'Money in' },
                        { id: 'OUT', label: 'Money out' },
                      ] as const
                    ).map((f) => (
                      <button
                        key={f.id}
                        type="button"
                        onClick={() => setWalletFlowFilter(f.id)}
                        className={`rounded-lg px-2.5 py-1 font-medium ${
                          walletFlowFilter === f.id ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
                        }`}
                      >
                        {f.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              {walletTransactions.length === 0 ? (
                <p className="py-10 text-center text-xs text-slate-500">No wallet activity recorded yet.</p>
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
                      {walletTransactions.map((tx) => (
                        <tr
                          key={tx.id}
                          onClick={() => setSelectedTx(tx)}
                          className="cursor-pointer hover:bg-slate-50"
                        >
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
        ) : (
          /* Beneficiary Tab matching Destinations-2.svg */
          <div className="rounded-2xl border border-[#E4E4E4] bg-white p-4">
            <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <h3 className="text-sm font-semibold text-slate-900">All Beneficiary</h3>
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
                  {(['ALL', 'ACTIVE', 'PAUSED'] as const).map((st) => (
                    <button
                      key={st}
                      type="button"
                      onClick={() => setBenStatusFilter(st)}
                      className={`rounded-lg px-2.5 py-1 font-medium capitalize ${
                        benStatusFilter === st ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
                      }`}
                    >
                      {st.toLowerCase()}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            {filteredBeneficiaries.length === 0 ? (
              <div className="py-12 text-center">
                <p className="text-sm font-semibold text-slate-800">No beneficiaries yet</p>
                <p className="mt-1 text-xs text-slate-500">
                  Add a Nigerian bank account recipient to send automated salary payouts.
                </p>
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-100 text-[11px] font-medium text-slate-400">
                      <th className="py-2.5 pr-3">Recipient / Entity</th>
                      <th className="py-2.5 px-3">Bank Name</th>
                      <th className="py-2.5 px-3">Account Number</th>
                      <th className="py-2.5 px-3">Category</th>
                      <th className="py-2.5 px-3">Next split</th>
                      <th className="py-2.5 pl-3 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {filteredBeneficiaries.map((b) => (
                      <tr key={b.id} className="hover:bg-slate-50">
                        <td className="py-3.5 pr-3 font-medium text-slate-900">{b.name}</td>
                        <td className="py-3.5 px-3 text-slate-700">{b.bankName}</td>
                        <td className="py-3.5 px-3 font-mono text-slate-600">
                          {maskAccountNumber(b.accountNumber)}
                        </td>
                        <td className="py-3.5 px-3">
                          <span className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-600">
                            {b.category}
                          </span>
                        </td>
                        <td className="py-3.5 px-3 font-medium text-slate-900">{b.nextSplitLabel}</td>
                        <td className="py-3.5 pl-3">
                          <div className="flex items-center justify-end gap-2">
                            <button
                              type="button"
                              title="View beneficiary"
                              onClick={() => navigate(`/destinations/beneficiary/${b.id}`)}
                              className="rounded-lg p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
                            >
                              <Eye className="h-4 w-4" />
                            </button>
                            <button
                              type="button"
                              title="Edit beneficiary"
                              onClick={() => {
                                setEditingBen(b);
                                setAddBenOpen(true);
                              }}
                              className="rounded-lg p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
                            >
                              <Pencil className="h-4 w-4" />
                            </button>
                            <button
                              type="button"
                              title="Delete beneficiary"
                              onClick={() => deleteBeneficiary(b.id)}
                              className="rounded-lg p-1 text-rose-500 hover:bg-rose-50"
                            >
                              <Trash2 className="h-4 w-4" />
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>

      <CreateWalletModal open={createWalletOpen} onClose={() => setCreateWalletOpen(false)} />
      <AddBeneficiaryModal
        open={addBenOpen}
        onClose={() => setAddBenOpen(false)}
        editingBeneficiary={editingBen}
      />
      <ReceiptModal open={!!selectedTx} onClose={() => setSelectedTx(null)} transaction={selectedTx} />
    </main>
  );
};

import React, { createContext, useContext, useEffect, useMemo, useState, useCallback } from 'react';
import {
  AppPersistedState,
  createInitialState,
  createVerifiedDemoState,
  loadPersistedState,
  mockVerifyKyc,
  savePersistedState,
} from '../api/mockClient';
import { AllocationPlan, buildAllocationPlan } from '../lib/allocationEngine';
import { formatKobo } from '../lib/money';
import {
  Beneficiary,
  LedgerTransaction,
  NigerianIdType,
  NotificationPreferences,
  RuleStatus,
  RuleType,
  SplitRule,
  UserProfile,
  Wallet,
  WalletColor,
} from '../types/paysplit';
import apiClient from '../api/client';

interface CreateWalletInput {
  name: string;
  category: string;
  targetKobo: number | null;
  color: WalletColor;
}

interface CreateBeneficiaryInput {
  name: string;
  bankName: string;
  accountNumber: string;
  category: string;
}

interface SaveRuleInput {
  id?: string;
  name: string;
  priority: number;
  ruleType: RuleType;
  value: number;
  destinationType: 'WALLET' | 'BENEFICIARY';
  targetWalletId?: string;
  beneficiaryId?: string;
}

interface SimulatePayInResult {
  transaction: LedgerTransaction;
  splitPlan?: AllocationPlan;
}

interface RunSplitResult {
  ok: boolean;
  error?: string;
  plan?: AllocationPlan;
  createdTransactions?: LedgerTransaction[];
}

interface AppContextValue {
  state: AppPersistedState;
  totalInWalletsKobo: number;
  plannedAllocation: AllocationPlan;
  unreadNotificationsCount: number;
  // Auth
  setAuth: (user: UserProfile, isAuthenticated?: boolean) => void;
  logout: () => Promise<void>;
  resetDemoData: () => void;
  // Profile & KYC
  updateProfile: (patch: Partial<UserProfile>) => void;
  updateNotificationPrefs: (prefs: NotificationPreferences) => void;
  completeKyc: (input: {
    firstName: string;
    lastName: string;
    phone: string;
    idType: NigerianIdType;
    idNumber: string;
  }) => Promise<{ verified: boolean; reason?: string }>;
  completeSetupWizard: (patch?: Partial<UserProfile>) => void;
  // Wallets
  createWallet: (input: CreateWalletInput) => Wallet;
  updateWallet: (walletId: string, patch: Partial<CreateWalletInput>) => void;
  moveWalletToSalary: (walletId: string, amountKobo: number) => { ok: boolean; error?: string };
  // Beneficiaries
  createBeneficiary: (input: CreateBeneficiaryInput) => Beneficiary;
  updateBeneficiary: (id: string, patch: Partial<Beneficiary>) => void;
  deleteBeneficiary: (id: string) => void;
  // Split Rules
  saveRule: (input: SaveRuleInput) => SplitRule;
  toggleRuleStatus: (ruleId: string, status?: RuleStatus) => void;
  deleteRule: (ruleId: string) => void;
  // Pay-in & Split execution
  simulateSalaryPayIn: (params: {
    amountKobo: number;
    employerName?: string;
    autoSplit?: boolean;
  }) => SimulatePayInResult;
  executeSplitRun: (customAmountKobo?: number) => RunSplitResult;
  // Notifications
  markAllNotificationsRead: () => void;
}

const AppStateContext = createContext<AppContextValue | undefined>(undefined);

function makeRef(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  const rand = String(Math.floor(1000 + Math.random() * 9000));
  return `PAY-${y}${m}${d}-${rand}`;
}

export const AppStateProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [state, setState] = useState<AppPersistedState>(() => loadPersistedState());

  useEffect(() => {
    savePersistedState(state);
  }, [state]);

  const totalInWalletsKobo = useMemo(
    () => state.wallets.reduce((sum, w) => sum + w.balanceKobo, 0),
    [state.wallets]
  );

  const baselineSalaryForPreview =
    state.user.monthlySalaryKobo > 0 ? state.user.monthlySalaryKobo : state.salaryBalanceKobo;

  const plannedAllocation = useMemo(
    () => buildAllocationPlan(Math.max(0, baselineSalaryForPreview), state.rules),
    [baselineSalaryForPreview, state.rules]
  );

  const unreadNotificationsCount = useMemo(
    () => state.notifications.filter((n) => !n.read).length,
    [state.notifications]
  );

  const logout = useCallback(async () => {
    await apiClient.logout();
    setState((prev) => ({ ...prev, isAuthenticated: false, isDemoSession: false }));
  }, []);

  const setAuth = useCallback((user: UserProfile, isAuthenticated = true) => {
    setState((prev) => ({
      ...(isAuthenticated && prev.user.id === user.id ? prev : createInitialState()),
      isAuthenticated,
      isDemoSession: false,
      user,
    }));
  }, []);

  const resetDemoData = () => {
    setState(createVerifiedDemoState());
  };

  const updateProfile = useCallback((patch: Partial<UserProfile>) => {
    setState((prev) => ({
      ...prev,
      user: { ...prev.user, ...patch },
    }));
  }, []);

  const updateNotificationPrefs = (prefs: NotificationPreferences) => {
    setState((prev) => ({ ...prev, notificationPrefs: prefs }));
  };

  const completeKyc: AppContextValue['completeKyc'] = async (input) => {
    const res = await mockVerifyKyc({ idType: input.idType, idNumber: input.idNumber });
    if (!res.verified) return res;

    setState((prev) => ({
      ...prev,
      user: {
        ...prev.user,
        firstName: input.firstName.trim() || prev.user.firstName,
        lastName: input.lastName.trim() || prev.user.lastName,
        phone: input.phone.trim() || prev.user.phone,
        kycStatus: 'VERIFIED',
        kycIdType: input.idType,
        kycLast4: input.idNumber.trim().slice(-4),
        tierLabel: 'Tier 2',
      },
      notifications: [
        {
          id: `notif_${Date.now()}`,
          title: 'KYC Verification Approved',
          body: `Your ${input.idType} ending in ${input.idNumber.slice(-4)} is verified. Automated salary splitting is now unlocked.`,
          createdAt: new Date().toISOString(),
          read: false,
          linkTo: '/split-rules',
        },
        ...prev.notifications,
      ],
    }));

    return { verified: true };
  };

  const completeSetupWizard = (patch?: Partial<UserProfile>) => {
    setState((prev) => ({
      ...prev,
      user: {
        ...prev.user,
        ...patch,
        onboardingWizardCompleted: true,
      },
    }));
  };

  const createWallet = (input: CreateWalletInput): Wallet => {
    const newWallet: Wallet = {
      id: `wal_${Date.now()}`,
      name: input.name.trim(),
      category: input.category,
      balanceKobo: 0,
      targetKobo: input.targetKobo,
      totalAllocatedKobo: 0,
      totalMovedBackKobo: 0,
      color: input.color,
      createdAt: new Date().toISOString(),
    };
    setState((prev) => ({
      ...prev,
      wallets: [newWallet, ...prev.wallets],
    }));
    return newWallet;
  };

  const updateWallet = (walletId: string, patch: Partial<CreateWalletInput>) => {
    setState((prev) => ({
      ...prev,
      wallets: prev.wallets.map((w) => (w.id === walletId ? { ...w, ...patch } : w)),
    }));
  };

  const moveWalletToSalary = (walletId: string, amountKobo: number) => {
    const target = state.wallets.find((w) => w.id === walletId);
    if (!target) return { ok: false, error: 'Wallet not found' };
    if (amountKobo <= 0) return { ok: false, error: 'Amount must be greater than zero' };
    if (amountKobo > target.balanceKobo) {
      return { ok: false, error: 'Insufficient balance in this wallet' };
    }

    const tx: LedgerTransaction = {
      id: `tx_${Date.now()}`,
      reference: makeRef(),
      destinationLabel: `${target.name} → Salary Account`,
      category: target.category,
      kind: 'WALLET_TO_SALARY',
      walletId: target.id,
      dateIso: new Date().toISOString(),
      status: 'Success',
      amountKobo,
      signedDisplayKobo: amountKobo,
      note: `Moved ${formatKobo(amountKobo)} from ${target.name} back to Salary Account`,
    };

    setState((prev) => ({
      ...prev,
      salaryBalanceKobo: prev.salaryBalanceKobo + amountKobo,
      wallets: prev.wallets.map((w) =>
        w.id === walletId
          ? {
              ...w,
              balanceKobo: w.balanceKobo - amountKobo,
              totalMovedBackKobo: w.totalMovedBackKobo + amountKobo,
            }
          : w
      ),
      transactions: [tx, ...prev.transactions],
      notifications: [
        {
          id: `notif_${Date.now()}`,
          title: 'Funds Moved to Salary Account',
          body: `${formatKobo(amountKobo)} moved from ${target.name} back into your Salary Account.`,
          createdAt: new Date().toISOString(),
          read: false,
          linkTo: `/destinations/wallet/${target.id}`,
        },
        ...prev.notifications,
      ],
    }));
    return { ok: true };
  };

  const createBeneficiary = (input: CreateBeneficiaryInput): Beneficiary => {
    const ben: Beneficiary = {
      id: `ben_${Date.now()}`,
      name: input.name.trim(),
      bankName: input.bankName,
      accountNumber: input.accountNumber.trim(),
      category: input.category,
      status: 'ACTIVE',
      nextSplitLabel: `${state.user.expectedPaydayDay}th`,
      totalSentKobo: 0,
      createdAt: new Date().toISOString(),
    };
    setState((prev) => ({
      ...prev,
      beneficiaries: [ben, ...prev.beneficiaries],
    }));
    return ben;
  };

  const updateBeneficiary = (id: string, patch: Partial<Beneficiary>) => {
    setState((prev) => ({
      ...prev,
      beneficiaries: prev.beneficiaries.map((b) => (b.id === id ? { ...b, ...patch } : b)),
    }));
  };

  const deleteBeneficiary = (id: string) => {
    setState((prev) => ({
      ...prev,
      beneficiaries: prev.beneficiaries.filter((b) => b.id !== id),
      rules: prev.rules.filter((r) => r.beneficiaryId !== id),
    }));
  };

  const saveRule = (input: SaveRuleInput): SplitRule => {
    const now = new Date().toISOString();
    if (input.id) {
      let updated!: SplitRule;
      setState((prev) => ({
        ...prev,
        rules: prev.rules.map((r) => {
          if (r.id !== input.id) return r;
          updated = {
            ...r,
            name: input.name.trim(),
            priority: input.priority,
            ruleType: input.ruleType,
            value: input.value,
            destinationType: input.destinationType,
            targetWalletId: input.destinationType === 'WALLET' ? input.targetWalletId : undefined,
            beneficiaryId: input.destinationType === 'BENEFICIARY' ? input.beneficiaryId : undefined,
            updatedAt: now,
          };
          return updated;
        }),
      }));
      return updated;
    }

    const created: SplitRule = {
      id: `rule_${Date.now()}`,
      name: input.name.trim(),
      priority: input.priority,
      ruleType: input.ruleType,
      value: input.value,
      destinationType: input.destinationType,
      targetWalletId: input.destinationType === 'WALLET' ? input.targetWalletId : undefined,
      beneficiaryId: input.destinationType === 'BENEFICIARY' ? input.beneficiaryId : undefined,
      status: 'ACTIVE',
      allocatedThisMonthKobo: 0,
      createdAt: now,
      updatedAt: now,
    };
    setState((prev) => ({
      ...prev,
      rules: [...prev.rules, created],
    }));
    return created;
  };

  const toggleRuleStatus = (ruleId: string, status?: RuleStatus) => {
    setState((prev) => ({
      ...prev,
      rules: prev.rules.map((r) =>
        r.id === ruleId
          ? {
              ...r,
              status: status ?? (r.status === 'ACTIVE' ? 'PAUSED' : 'ACTIVE'),
              updatedAt: new Date().toISOString(),
            }
          : r
      ),
    }));
  };

  const deleteRule = (ruleId: string) => {
    setState((prev) => ({
      ...prev,
      rules: prev.rules.filter((r) => r.id !== ruleId),
    }));
  };

  const applySplitOnState = (
    prev: AppPersistedState,
    amountToSplitKobo: number
  ): { nextState: AppPersistedState; plan: AllocationPlan; createdTransactions: LedgerTransaction[] } => {
    const plan = buildAllocationPlan(amountToSplitKobo, prev.rules);
    const nowIso = new Date().toISOString();
    const createdTransactions: LedgerTransaction[] = [];

    let updatedWallets = [...prev.wallets];
    let updatedBeneficiaries = [...prev.beneficiaries];
    let updatedRules = [...prev.rules];

    plan.allocated.forEach((item, idx) => {
      const ruleObj = updatedRules.find((r) => r.id === item.ruleId);
      const txTime = new Date(Date.now() + idx * 500).toISOString();

      if (item.destinationType === 'WALLET' && item.targetWalletId) {
        const wal = updatedWallets.find((w) => w.id === item.targetWalletId);
        updatedWallets = updatedWallets.map((w) =>
          w.id === item.targetWalletId
            ? {
                ...w,
                balanceKobo: w.balanceKobo + item.amountKobo,
                totalAllocatedKobo: w.totalAllocatedKobo + item.amountKobo,
              }
            : w
        );
        createdTransactions.push({
          id: `tx_${Date.now()}_${idx}`,
          reference: makeRef(),
          destinationLabel: wal ? `${wal.name} Wallet` : item.ruleName,
          category: wal?.category ?? 'Savings',
          kind: 'WALLET_SPLIT',
          walletId: item.targetWalletId,
          ruleId: item.ruleId,
          dateIso: txTime,
          status: 'Success',
          amountKobo: item.amountKobo,
          signedDisplayKobo: -item.amountKobo,
          note: `Split rule "${item.ruleName}" executed`,
        });
      } else if (item.destinationType === 'BENEFICIARY' && item.beneficiaryId) {
        const ben = updatedBeneficiaries.find((b) => b.id === item.beneficiaryId);
        updatedBeneficiaries = updatedBeneficiaries.map((b) =>
          b.id === item.beneficiaryId
            ? { ...b, totalSentKobo: b.totalSentKobo + item.amountKobo }
            : b
        );
        createdTransactions.push({
          id: `tx_${Date.now()}_${idx}`,
          reference: makeRef(),
          destinationLabel: ben ? `Transfer to ${ben.name}` : item.ruleName,
          category: ben?.category ?? 'Transfer',
          kind: 'BENEFICIARY_PAYOUT',
          beneficiaryId: item.beneficiaryId,
          ruleId: item.ruleId,
          dateIso: txTime,
          status: 'Success',
          amountKobo: item.amountKobo,
          signedDisplayKobo: -item.amountKobo,
          note: `Automated payout for rule "${item.ruleName}"`,
        });
      }

      if (ruleObj) {
        updatedRules = updatedRules.map((r) =>
          r.id === item.ruleId
            ? { ...r, allocatedThisMonthKobo: r.allocatedThisMonthKobo + item.amountKobo, updatedAt: nowIso }
            : r
        );
      }
    });

    plan.skipped.forEach((skip, idx) => {
      createdTransactions.push({
        id: `tx_skip_${Date.now()}_${idx}`,
        reference: makeRef(),
        destinationLabel: `Skipped: ${skip.ruleName}`,
        category: 'Skipped Rule',
        kind: 'BENEFICIARY_PAYOUT',
        ruleId: skip.ruleId,
        dateIso: nowIso,
        status: 'Skipped',
        amountKobo: skip.requiredKobo,
        signedDisplayKobo: 0,
        note: `Insufficient balance: required ${formatKobo(skip.requiredKobo)}, available ${formatKobo(skip.availableKobo)}`,
      });
    });

    const newNotifications = [
      {
        id: `notif_${Date.now()}_split`,
        title: plan.skipped.length > 0 ? 'Split Run Partial (Rule Skipped)' : 'Split Run Executed',
        body: `Allocated ${formatKobo(plan.totalAllocatedKobo)} across ${plan.allocated.length} rules. ${
          plan.skipped.length > 0 ? `${plan.skipped.length} rule(s) skipped due to balance.` : ''
        }`,
        createdAt: nowIso,
        read: false,
        linkTo: '/transactions',
      },
      ...prev.notifications,
    ];

    const nextState: AppPersistedState = {
      ...prev,
      salaryBalanceKobo: prev.salaryBalanceKobo - plan.totalAllocatedKobo,
      wallets: updatedWallets,
      beneficiaries: updatedBeneficiaries,
      rules: updatedRules,
      transactions: [...createdTransactions.reverse(), ...prev.transactions],
      notifications: newNotifications,
    };

    return { nextState, plan, createdTransactions };
  };

  const simulateSalaryPayIn: AppContextValue['simulateSalaryPayIn'] = ({
    amountKobo,
    employerName,
    autoSplit = false,
  }) => {
    const employer = employerName?.trim() || state.user.employerName || 'Payroll Employer';
    const nowIso = new Date().toISOString();
    const inflowTx: LedgerTransaction = {
      id: `tx_in_${Date.now()}`,
      reference: makeRef(),
      destinationLabel: `Transfer from ${employer}`,
      category: 'Salary',
      kind: 'SALARY_INFLOW',
      dateIso: nowIso,
      status: 'Success',
      amountKobo,
      signedDisplayKobo: amountKobo,
      note: `Simulated Paystack DVA salary credit from ${employer}`,
    };

    let splitPlan: AllocationPlan | undefined;

    setState((prev) => {
      const credited: AppPersistedState = {
        ...prev,
        user: {
          ...prev.user,
          employerName: employer,
          monthlySalaryKobo: prev.user.monthlySalaryKobo > 0 ? prev.user.monthlySalaryKobo : amountKobo,
        },
        salaryBalanceKobo: prev.salaryBalanceKobo + amountKobo,
        transactions: [inflowTx, ...prev.transactions],
        notifications: [
          {
            id: `notif_in_${Date.now()}`,
            title: 'Salary Credit Received',
            body: `${employer} credited ${formatKobo(amountKobo)} to your PaySplit Salary Account.`,
            createdAt: nowIso,
            read: false,
            linkTo: '/dashboard',
          },
          ...prev.notifications,
        ],
      };

      if (autoSplit && credited.user.kycStatus === 'VERIFIED' && credited.rules.some((r) => r.status === 'ACTIVE')) {
        const splitRes = applySplitOnState(credited, amountKobo);
        splitPlan = splitRes.plan;
        return splitRes.nextState;
      }

      return credited;
    });

    return { transaction: inflowTx, splitPlan };
  };

  const executeSplitRun = (customAmountKobo?: number): RunSplitResult => {
    if (state.user.kycStatus !== 'VERIFIED') {
      return {
        ok: false,
        error: 'KYC verification is required before executing salary splits. Complete onboarding to unlock.',
      };
    }

    const amountToSplit = customAmountKobo ?? state.salaryBalanceKobo;
    if (amountToSplit <= 0 || amountToSplit > state.salaryBalanceKobo) {
      return {
        ok: false,
        error: 'Available salary balance is ₦0. Simulate a salary pay-in first to fund your account.',
      };
    }

    const activeRules = state.rules.filter((r) => r.status === 'ACTIVE');
    if (activeRules.length === 0) {
      return {
        ok: false,
        error: 'No active split rules configured. Add or unpause a rule first.',
      };
    }

    let resultPlan!: AllocationPlan;
    let createdTxs: LedgerTransaction[] = [];

    setState((prev) => {
      const res = applySplitOnState(prev, amountToSplit);
      resultPlan = res.plan;
      createdTxs = res.createdTransactions;
      return res.nextState;
    });

    return { ok: true, plan: resultPlan, createdTransactions: createdTxs };
  };

  const markAllNotificationsRead = () => {
    setState((prev) => ({
      ...prev,
      notifications: prev.notifications.map((n) => ({ ...n, read: true })),
    }));
  };

  const value: AppContextValue = {
    state,
    totalInWalletsKobo,
    plannedAllocation,
    unreadNotificationsCount,
    setAuth,
    logout,
    resetDemoData,
    updateProfile,
    updateNotificationPrefs,
    completeKyc,
    completeSetupWizard,
    createWallet,
    updateWallet,
    moveWalletToSalary,
    createBeneficiary,
    updateBeneficiary,
    deleteBeneficiary,
    saveRule,
    toggleRuleStatus,
    deleteRule,
    simulateSalaryPayIn,
    executeSplitRun,
    markAllNotificationsRead,
  };

  return <AppStateContext.Provider value={value}>{children}</AppStateContext.Provider>;
};

export function useAppState(): AppContextValue {
  const ctx = useContext(AppStateContext);
  if (!ctx) throw new Error('useAppState must be used within AppStateProvider');
  return ctx;
}
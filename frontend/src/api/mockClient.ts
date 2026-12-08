import {
  Beneficiary,
  LedgerTransaction,
  NigerianIdType,
  NotificationItem,
  NotificationPreferences,
  SplitRule,
  UserProfile,
  Wallet,
} from '../types/paysplit';

export interface AppPersistedState {
  isAuthenticated: boolean;
  isDemoSession?: boolean;
  user: UserProfile;
  salaryBalanceKobo: number;
  wallets: Wallet[];
  beneficiaries: Beneficiary[];
  rules: SplitRule[];
  transactions: LedgerTransaction[];
  notifications: NotificationItem[];
  notificationPrefs: NotificationPreferences;
}

const STORAGE_KEY = 'paysplit_app_state_v1';

export function createVerifiedDemoState(): AppPersistedState {
  return {
    isAuthenticated: true,
    isDemoSession: true,
    user: {
      id: 'usr_paul_01',
      accountCode: 'USER0842196',
      firstName: 'Paul',
      lastName: 'Clarke',
      email: 'paulclarke@gmail.com',
      phone: '+234 803 567 4567',
      memberSince: 'January 2024',
      kycStatus: 'VERIFIED',
      kycIdType: 'BVN',
      kycLast4: '8239',
      tierLabel: 'Tier 2',
      dvaBankName: 'Providus Bank / PaySplit',
      dvaAccountNumber: '1029384756',
      dvaAccountName: 'Paul Clarke',
      employerName: 'Talent Nation',
      monthlySalaryKobo: 85_000_000, // ₦850,000
      expectedPaydayDay: 25,
      onboardingWizardCompleted: true,
    },
    salaryBalanceKobo: 85_000_000, // ₦850,000 ready to split or current remaining
    wallets: [
      {
        id: 'wal_dec_trip',
        name: 'Dec Trip Fund',
        category: 'Vacation',
        balanceKobo: 45_000_000, // ₦450,000
        targetKobo: 150_000_000, // ₦1,500,000
        totalAllocatedKobo: 55_000_000,
        totalMovedBackKobo: 10_000_000,
        color: 'green',
        createdAt: '2025-10-12T10:00:00Z',
      },
      {
        id: 'wal_emergency',
        name: 'Emergency Buffer',
        category: 'Emergency',
        balanceKobo: 62_000_000, // ₦620,000
        targetKobo: 100_000_000, // ₦1,000,000
        totalAllocatedKobo: 62_000_000,
        totalMovedBackKobo: 0,
        color: 'red',
        createdAt: '2025-09-01T09:00:00Z',
      },
      {
        id: 'wal_wealth',
        name: 'Wealth Pocket',
        category: 'Investment',
        balanceKobo: 54_000_000, // ₦540,000
        targetKobo: 60_000_000, // ₦600,000
        totalAllocatedKobo: 54_000_000,
        totalMovedBackKobo: 0,
        color: 'purple',
        createdAt: '2025-08-20T14:30:00Z',
      },
    ],
    beneficiaries: [
      {
        id: 'ben_funke',
        name: 'Mrs. Funke Adebayo',
        bankName: 'GTBank PLC',
        accountNumber: '0123454857',
        category: 'Family Support',
        status: 'ACTIVE',
        nextSplitLabel: 'Nov 25th',
        totalSentKobo: 25_000_000,
        createdAt: '2025-09-10T11:00:00Z',
      },
      {
        id: 'ben_landlord',
        name: 'Adebisi Estates Ltd',
        bankName: 'Zenith Bank PLC',
        accountNumber: '2004569912',
        category: 'Rent & Housing',
        status: 'ACTIVE',
        nextSplitLabel: 'Nov 25th',
        totalSentKobo: 42_500_000,
        createdAt: '2025-09-12T12:00:00Z',
      },
      {
        id: 'ben_ikecd',
        name: 'Ikeja Electric (IKEDC)',
        bankName: 'Access Bank PLC',
        accountNumber: '0098123341',
        category: 'Utilities',
        status: 'PAUSED',
        nextSplitLabel: 'Paused',
        totalSentKobo: 9_000_000,
        createdAt: '2025-10-01T08:00:00Z',
      },
    ],
    rules: [
      {
        id: 'rule_1',
        name: "Mother's Monthly Allowance",
        priority: 1,
        ruleType: 'FIXED_KOBO',
        value: 8_500_000, // ₦85,000
        destinationType: 'BENEFICIARY',
        beneficiaryId: 'ben_funke',
        status: 'ACTIVE',
        allocatedThisMonthKobo: 8_500_000,
        createdAt: '2025-11-21T12:00:00Z',
        updatedAt: '2025-11-21T12:00:00Z',
      },
      {
        id: 'rule_2',
        name: 'Emergency Fund',
        priority: 2,
        ruleType: 'PERCENT_OF_SALARY',
        value: 20, // 20%
        destinationType: 'WALLET',
        targetWalletId: 'wal_emergency',
        status: 'ACTIVE',
        allocatedThisMonthKobo: 17_000_000,
        createdAt: '2025-11-21T12:00:00Z',
        updatedAt: '2025-11-21T12:00:00Z',
      },
      {
        id: 'rule_3',
        name: 'Annual Rent Reserve',
        priority: 3,
        ruleType: 'FIXED_KOBO',
        value: 15_000_000, // ₦150,000
        destinationType: 'BENEFICIARY',
        beneficiaryId: 'ben_landlord',
        status: 'ACTIVE',
        allocatedThisMonthKobo: 15_000_000,
        createdAt: '2025-11-21T12:00:00Z',
        updatedAt: '2025-11-21T12:00:00Z',
      },
      {
        id: 'rule_4',
        name: 'Wealth Index Pocket',
        priority: 4,
        ruleType: 'PERCENT_OF_SALARY',
        value: 15, // 15%
        destinationType: 'WALLET',
        targetWalletId: 'wal_wealth',
        status: 'ACTIVE',
        allocatedThisMonthKobo: 12_750_000,
        createdAt: '2025-11-21T12:00:00Z',
        updatedAt: '2025-11-21T12:00:00Z',
      },
      {
        id: 'rule_5',
        name: 'Dec Trip Fund',
        priority: 5,
        ruleType: 'PERCENT_OF_SALARY',
        value: 10, // 10%
        destinationType: 'WALLET',
        targetWalletId: 'wal_dec_trip',
        status: 'ACTIVE',
        allocatedThisMonthKobo: 8_500_000,
        createdAt: '2025-11-21T12:00:00Z',
        updatedAt: '2025-11-21T12:00:00Z',
      },
      {
        id: 'rule_6',
        name: 'Power Utility Reserve',
        priority: 6,
        ruleType: 'FIXED_KOBO',
        value: 3_000_000, // ₦30,000
        destinationType: 'BENEFICIARY',
        beneficiaryId: 'ben_ikecd',
        status: 'PAUSED',
        allocatedThisMonthKobo: 0,
        createdAt: '2025-11-21T12:00:00Z',
        updatedAt: '2025-11-21T12:00:00Z',
      },
    ],
    transactions: [
      {
        id: 'tx_1',
        reference: 'PAY-20251125-9901',
        destinationLabel: 'Transfer from Talent Nation',
        category: 'Salary',
        kind: 'SALARY_INFLOW',
        dateIso: '2025-11-25T09:15:00Z',
        status: 'Success',
        amountKobo: 85_000_000,
        signedDisplayKobo: 85_000_000,
        note: 'November monthly payroll inflow via Providus DVA',
      },
      {
        id: 'tx_2',
        reference: 'PAY-20251125-9902',
        destinationLabel: 'Emergency Buffer Wallet',
        category: 'Emergency',
        kind: 'WALLET_SPLIT',
        walletId: 'wal_emergency',
        ruleId: 'rule_2',
        dateIso: '2025-11-25T09:16:00Z',
        status: 'Success',
        amountKobo: 17_000_000,
        signedDisplayKobo: -17_000_000,
        note: 'Automated 20% salary split to Emergency Buffer',
      },
      {
        id: 'tx_3',
        reference: 'PAY-20251125-9903',
        destinationLabel: 'Transfer to Mrs. Funke Adebayo',
        category: 'Family Support',
        kind: 'BENEFICIARY_PAYOUT',
        beneficiaryId: 'ben_funke',
        ruleId: 'rule_1',
        dateIso: '2025-11-25T09:16:12Z',
        status: 'Success',
        amountKobo: 8_500_000,
        signedDisplayKobo: -8_500_000,
        note: "Mother's Monthly Allowance automated payout",
      },
      {
        id: 'tx_4',
        reference: 'PAY-20251125-9904',
        destinationLabel: 'Transfer to Adebisi Estates Ltd',
        category: 'Rent & Housing',
        kind: 'BENEFICIARY_PAYOUT',
        beneficiaryId: 'ben_landlord',
        ruleId: 'rule_3',
        dateIso: '2025-11-25T09:16:20Z',
        status: 'Success',
        amountKobo: 15_000_000,
        signedDisplayKobo: -15_000_000,
        note: 'Annual Rent Reserve monthly transfer',
      },
      {
        id: 'tx_5',
        reference: 'PAY-20251125-9905',
        destinationLabel: 'Wealth Pocket Wallet',
        category: 'Investment',
        kind: 'WALLET_SPLIT',
        walletId: 'wal_wealth',
        ruleId: 'rule_4',
        dateIso: '2025-11-25T09:16:30Z',
        status: 'Success',
        amountKobo: 12_750_000,
        signedDisplayKobo: -12_750_000,
        note: 'Automated 15% split to Wealth Pocket',
      },
      {
        id: 'tx_6',
        reference: 'PAY-20251125-9906',
        destinationLabel: 'Dec Trip Fund Wallet',
        category: 'Vacation',
        kind: 'WALLET_SPLIT',
        walletId: 'wal_dec_trip',
        ruleId: 'rule_5',
        dateIso: '2025-11-25T09:16:40Z',
        status: 'Success',
        amountKobo: 8_500_000,
        signedDisplayKobo: -8_500_000,
        note: 'Automated 10% split to Dec Trip Fund',
      },
      {
        id: 'tx_7',
        reference: 'PAY-20251129-9910',
        destinationLabel: 'Dec Trip Fund → Salary Account',
        category: 'Savings',
        kind: 'WALLET_TO_SALARY',
        walletId: 'wal_dec_trip',
        dateIso: '2025-11-29T14:20:00Z',
        status: 'Success',
        amountKobo: 10_000_000,
        signedDisplayKobo: 10_000_000,
        note: 'Moved funds from Dec Trip Fund back to main salary account',
      },
    ],
    notifications: [
      {
        id: 'notif_1',
        title: 'Split Run Completed',
        body: 'Split ₦612,500 across 5 active rules (3 wallets & 2 beneficiaries). ₦237,500 left in salary account.',
        createdAt: '2025-11-25T09:17:00Z',
        read: false,
        linkTo: '/transactions',
      },
      {
        id: 'notif_2',
        title: 'Salary Inflow Confirmed',
        body: 'Talent Nation credited ₦850,000 to your Providus Bank PaySplit virtual account.',
        createdAt: '2025-11-25T09:15:00Z',
        read: false,
        linkTo: '/dashboard',
      },
    ],
    notificationPrefs: {
      push: { salaryReceived: true, splitCompleted: true, ruleSkipped: true, weeklySummary: false },
      sms: { salaryReceived: true, splitCompleted: false, ruleSkipped: true, weeklySummary: false },
      email: { salaryReceived: true, splitCompleted: true, ruleSkipped: true, weeklySummary: true },
    },
  };
}

export function createNewUserState(input: {
  firstName: string;
  lastName: string;
  email: string;
  phone?: string;
}): AppPersistedState {
  const fullName = `${input.firstName} ${input.lastName}`.trim();
  const suffix = String(Math.floor(1000 + Math.random() * 9000));
  return {
    isAuthenticated: true,
    user: {
      id: `usr_${Date.now()}`,
      accountCode: `USER${Math.floor(1000000 + Math.random() * 9000000)}`,
      firstName: input.firstName.trim() || 'Alex',
      lastName: input.lastName.trim() || 'Adeyemi',
      email: input.email.trim(),
      phone: input.phone?.trim() || '+234 800 000 0000',
      memberSince: new Date().toLocaleDateString('en-US', { month: 'long', year: 'numeric' }),
      kycStatus: 'UNVERIFIED',
      tierLabel: 'Tier 0 (Unverified)',
      dvaBankName: 'Providus Bank / PaySplit',
      dvaAccountNumber: `102938${suffix}`,
      dvaAccountName: fullName || 'PaySplit User',
      employerName: '',
      monthlySalaryKobo: 0,
      expectedPaydayDay: 25,
      onboardingWizardCompleted: false,
    },
    salaryBalanceKobo: 0,
    wallets: [],
    beneficiaries: [],
    rules: [],
    transactions: [],
    notifications: [
      {
        id: 'notif_welcome',
        title: 'Welcome to PaySplit',
        body: 'Complete KYC verification to unlock automated salary splitting and your dedicated Providus account.',
        createdAt: new Date().toISOString(),
        read: false,
        linkTo: '/kyc',
      },
    ],
    notificationPrefs: {
      push: { salaryReceived: true, splitCompleted: true, ruleSkipped: true, weeklySummary: false },
      sms: { salaryReceived: true, splitCompleted: false, ruleSkipped: true, weeklySummary: false },
      email: { salaryReceived: true, splitCompleted: true, ruleSkipped: true, weeklySummary: true },
    },
  };
}

export function createInitialState(): AppPersistedState {
  return {
    isAuthenticated: false,
    user: {
      id: '',
      accountCode: '',
      firstName: '',
      lastName: '',
      email: '',
      phone: '',
      memberSince: '',
      kycStatus: 'UNVERIFIED',
      tierLabel: 'Tier 0 (Unverified)',
      dvaBankName: 'Providus Bank / PaySplit',
      dvaAccountNumber: '',
      dvaAccountName: '',
      employerName: '',
      monthlySalaryKobo: 0,
      expectedPaydayDay: 25,
      onboardingWizardCompleted: false,
    },
    salaryBalanceKobo: 0,
    wallets: [],
    beneficiaries: [],
    rules: [],
    transactions: [],
    notifications: [],
    notificationPrefs: {
      push: { salaryReceived: true, splitCompleted: true, ruleSkipped: true, weeklySummary: false },
      sms: { salaryReceived: true, splitCompleted: false, ruleSkipped: true, weeklySummary: false },
      email: { salaryReceived: true, splitCompleted: true, ruleSkipped: true, weeklySummary: true },
    },
  };
}

export function loadPersistedState(): AppPersistedState {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return createInitialState();
    return JSON.parse(raw) as AppPersistedState;
  } catch {
    return createInitialState();
  }
}

export function savePersistedState(state: AppPersistedState): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch {
    // Ignore storage quota issues in restricted browsers
  }
}

export async function mockVerifyKyc(params: {
  idType: NigerianIdType;
  idNumber: string;
}): Promise<{ verified: boolean; reason?: string }> {
  await new Promise((r) => setTimeout(r, 450));
  const cleaned = params.idNumber.trim();
  if (!/^\d{11}$/.test(cleaned)) {
    return { verified: false, reason: `${params.idType} must be exactly 11 digits.` };
  }
  if (cleaned === '00000000000') {
    return { verified: false, reason: 'Identity could not be verified by provider.' };
  }
  return { verified: true };
}

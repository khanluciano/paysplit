export type RuleType = 'FIXED_KOBO' | 'PERCENT_OF_SALARY';
export type RuleStatus = 'ACTIVE' | 'PAUSED' | 'DRAFT';
export type DestinationType = 'WALLET' | 'BENEFICIARY';
export type KycStatus = 'UNVERIFIED' | 'VERIFIED';
export type NigerianIdType = 'BVN' | 'NIN';

export type WalletColor = 'green' | 'red' | 'purple' | 'blue' | 'amber';

export interface UserProfile {
  id: string;
  accountCode: string;
  firstName: string;
  lastName: string;
  email: string;
  phone: string;
  memberSince: string;
  kycStatus: KycStatus;
  kycIdType?: NigerianIdType;
  kycLast4?: string;
  tierLabel: string;
  dvaBankName: string;
  dvaAccountNumber: string;
  dvaAccountName: string;
  dvaStatus?: 'NOT_REQUESTED' | 'ACTIVE' | 'FAILED';
  employerName: string;
  monthlySalaryKobo: number;
  expectedPaydayDay: number;
  onboardingWizardCompleted: boolean;
  mfaEnabled?: boolean;
}

export interface Wallet {
  id: string;
  name: string;
  category: string;
  balanceKobo: number;
  targetKobo: number | null;
  totalAllocatedKobo: number;
  totalMovedBackKobo: number;
  color: WalletColor;
  description?: string;
  createdAt: string;
}

export interface Beneficiary {
  id: string;
  name: string;
  bankName: string;
  accountNumber: string;
  bankCode?: string;
  accountName?: string;
  category: string;
  status: 'ACTIVE' | 'PAUSED';
  nextSplitLabel: string;
  totalSentKobo: number;
  createdAt: string;
}

export interface SplitRule {
  id: string;
  name: string;
  priority: number;
  ruleType: RuleType;
  value: number; // kobo if FIXED_KOBO, integer percent (1..100) if PERCENT_OF_SALARY
  destinationType: DestinationType;
  targetWalletId?: string;
  beneficiaryId?: string;
  status: RuleStatus;
  allocatedThisMonthKobo: number;
  createdAt: string;
  updatedAt: string;
}

export type TransactionKind = 'SALARY_INFLOW' | 'WALLET_SPLIT' | 'BENEFICIARY_PAYOUT' | 'WALLET_TO_SALARY';
export type TransactionStatus = 'Success' | 'Pending' | 'Failed' | 'Skipped' | 'Reversed' | 'Retrying';

export interface LedgerTransaction {
  id: string;
  reference: string;
  destinationLabel: string;
  category: string;
  kind: TransactionKind;
  walletId?: string;
  beneficiaryId?: string;
  ruleId?: string;
  dateIso: string;
  status: TransactionStatus;
  amountKobo: number; // positive = inflow to salary/wallet, negative = outflow from salary
  signedDisplayKobo: number; // signed kobo relative to the salary account / main ledger view
  note?: string;
}

export interface NotificationItem {
  id: string;
  title: string;
  body: string;
  createdAt: string;
  read: boolean;
  linkTo?: string;
}

export interface NotificationPreferences {
  push: {
    salaryReceived: boolean;
    splitCompleted: boolean;
    ruleSkipped: boolean;
    weeklySummary: boolean;
  };
  sms: {
    salaryReceived: boolean;
    splitCompleted: boolean;
    ruleSkipped: boolean;
    weeklySummary: boolean;
  };
  email: {
    salaryReceived: boolean;
    splitCompleted: boolean;
    ruleSkipped: boolean;
    weeklySummary: boolean;
  };
}

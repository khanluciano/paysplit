import { ApiError } from '../api/client';

const API_BASE_URL =
  ((import.meta as unknown as { env?: Record<string, string | undefined> }).env?.VITE_API_URL)?.replace(/\/$/, '') ||
  'http://localhost:8000/api/v1';

// Separate from the customer token so the two sessions never mix.
const ADMIN_TOKEN_KEY = 'paysplit_admin_token';

export function getAdminToken(): string | null {
  try {
    return localStorage.getItem(ADMIN_TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setAdminToken(token: string): void {
  localStorage.setItem(ADMIN_TOKEN_KEY, token);
}

export function clearAdminToken(): void {
  try {
    localStorage.removeItem(ADMIN_TOKEN_KEY);
  } catch {
    /* storage unavailable */
  }
}

export interface AdminProfile {
  id: string;
  firstName: string;
  lastName: string;
  email: string;
  phone: string;
}

export interface AdminStats {
  totalUsers: number;
  verifiedUsers: number;
  unverifiedUsers: number;
  totalSalaryPaidKobo: number;
  pendingVerificationUsers: number;
  usersPaidCount: number;
}

export interface AdminUserRow {
  id: string;
  fullName: string;
  email: string;
  kycStatus: string;
  createdAt: string;
  salaryAccountNumber: string | null;
  payInEligible: boolean;
  payInIneligibleReason: string | null;
  country: string;
  kycIdType: string | null;
  bankName: string;
  maskedAccountNumber: string | null;
  totalPaidKobo: number;
  monthlySalaryKobo: number;
  expectedPaydayDay: number;
}

export interface AdminTransaction {
  id: string;
  reference: string;
  providerReference: string | null;
  kind: string;
  status: string;
  amountKobo: number;
  userId: string;
  userName: string;
  userEmail: string;
  note: string;
  destinationLabel: string;
  category: string;
  signedDisplayKobo: number;
  createdAt: string;
}

export interface Paged<T> {
  items: T[];
  total: number;
  page: number;
  pageSize: number;
}

export interface AdminWallet {
  id: string;
  name: string;
  category: string;
  balanceKobo: number;
  targetKobo: number | null;
  totalAllocatedKobo: number;
  totalMovedBackKobo: number;
  color: 'green' | 'red' | 'purple' | 'blue' | 'amber';
  createdAt: string;
  description: string;
}

export interface AdminBeneficiary {
  id: string;
  name: string;
  category: string;
  bankName: string;
  accountNumber: string; // masked
  accountName: string;
  status: 'ACTIVE' | 'PAUSED';
  createdAt: string;
}

export interface AdminRule {
  id: string;
  name: string;
  priority: number;
  ruleType: 'FIXED_KOBO' | 'PERCENT_OF_SALARY';
  value: number;
  destinationType: 'WALLET' | 'BENEFICIARY';
  destinationLabel: string;
  status: 'ACTIVE' | 'PAUSED' | 'DRAFT';
  allocatedThisMonthKobo: number;
  createdAt: string;
}

export interface AdminExecutionItem {
  ruleId: string;
  ruleName: string;
  destinationType: 'WALLET' | 'BENEFICIARY';
  destinationLabel: string;
  priority: number;
  requestedKobo: number;
  actualKobo: number;
  status: string;
  reason: string | null;
  availableKobo: number | null;
}

export interface AdminExecution {
  id: string;
  triggerType: 'AUTOMATIC' | 'MANUAL' | 'ADMIN_TEST';
  payCycle: string;
  salaryAmountKobo: number;
  totalWalletsKobo: number;
  totalBeneficiariesKobo: number;
  remainingKobo: number;
  status: string;
  createdAt: string;
  items: AdminExecutionItem[];
}

export interface AdminUserDetail {
  user: AdminUserRow;
  phone: string;
  country: string;
  employerName: string;
  kycIdType: string | null;
  kycLast4: string | null;
  salaryAccount: { accountNumber: string; balanceKobo: number } | null;
  salaryTransactions: AdminTransaction[];
  activity: AdminTransaction[];
  kycSubmittedAt: string | null;
  kycReason: string | null;
  wallets: AdminWallet[];
  beneficiaries: AdminBeneficiary[];
  rules: AdminRule[];
  executions: AdminExecution[];
}

async function adminRequest<T>(path: string, options: RequestInit = {}, authenticated = true): Promise<T> {
  const token = getAdminToken();
  if (authenticated && !token) throw new ApiError(401, 'Not signed in');
  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(authenticated && token ? { Authorization: `Bearer ${token}` } : {}),
      ...(options.headers ?? {}),
    },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    if (typeof data?.detail === 'string') detail = data.detail;
    else if (Array.isArray(data?.detail) && data.detail[0]?.msg) detail = data.detail[0].msg;
    throw new ApiError(res.status, detail);
  }
  return data as T;
}

function query(params: Record<string, string | number | undefined>): string {
  const sp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') sp.set(key, String(value));
  }
  const text = sp.toString();
  return text ? `?${text}` : '';
}

export async function adminLogin(email: string, password: string): Promise<void> {
  const data = await adminRequest<{ accessToken: string }>(
    '/admin/login',
    { method: 'POST', body: JSON.stringify({ email, password }) },
    false
  );
  setAdminToken(data.accessToken);
}

export const getAdminProfile = () => adminRequest<AdminProfile>('/admin/me');

export const updateAdminProfile = (body: Partial<Pick<AdminProfile, 'firstName' | 'lastName' | 'phone'>>) =>
  adminRequest<AdminProfile>('/admin/me', { method: 'PATCH', body: JSON.stringify(body) });

export const changeAdminPassword = (currentPassword: string, newPassword: string) =>
  adminRequest<{ message: string }>('/admin/me/change-password', {
    method: 'POST',
    body: JSON.stringify({ currentPassword, newPassword }),
  });

export const getAdminStats = () => adminRequest<AdminStats>('/admin/stats');

export const listAdminUsers = (p: { search?: string; kyc?: string; verified?: string; page?: number }) =>
  adminRequest<Paged<AdminUserRow>>(`/admin/users${query(p)}`);

export const getAdminUser = (id: string) => adminRequest<AdminUserDetail>(`/admin/users/${encodeURIComponent(id)}`);

export const listAdminTransactions = (p: {
  search?: string;
  status?: string;
  userId?: string;
  from?: string;
  to?: string;
  page?: number;
}) => adminRequest<Paged<AdminTransaction>>(`/admin/transactions${query(p)}`);

/* ---------- salary pay-ins (FR-32), reconciliation, password reset ---------- */
export interface AdminPayInPreview {
  userId: string;
  userName: string;
  eligible: boolean;
  ineligibleReason: string | null;
  bankName: string;
  accountNumber: string | null;
  accountName: string;
  salaryBalanceKobo: number;
  rules: AdminRule[];
}

export interface AdminPayIn {
  id: string;
  adminId: string;
  adminName: string;
  userId: string;
  userName: string;
  amountKobo: number;
  reference: string;
  environment: string;
  status: 'CONFIRMED' | 'DUPLICATE';
  splitResult: string | null;
  transactionId: string | null;
  executionId: string | null;
  createdAt: string;
  execution: AdminExecution | null;
}

export interface ReconciliationReport {
  ok: boolean;
  checkedAt: string;
  journalEntriesChecked: number;
  payoutsChecked: number;
  providerChecked: number;
  providerAvailable: boolean;
  findings: { kind: string; severity: 'error' | 'warning'; message: string; reference: string | null }[];
}

export const previewAdminPayIn = (userId: string) =>
  adminRequest<AdminPayInPreview>(`/admin/pay-ins/preview/${encodeURIComponent(userId)}`);

/** `idempotencyKey` makes a retry of the same click safe: the server returns the first result instead of paying twice. */
export const createAdminPayIn = (userId: string, amountKobo: number, idempotencyKey: string) =>
  adminRequest<AdminPayIn>('/admin/pay-ins', {
    method: 'POST',
    headers: { 'Idempotency-Key': idempotencyKey },
    body: JSON.stringify({ userId, amountKobo }),
  });

export const listAdminPayIns = (p: { userId?: string; page?: number }) =>
  adminRequest<Paged<AdminPayIn>>(`/admin/pay-ins${query(p)}`);

export const getAdminPayIn = (id: string) => adminRequest<AdminPayIn>(`/admin/pay-ins/${encodeURIComponent(id)}`);

export const getReconciliation = (providerCheck: boolean) =>
  adminRequest<ReconciliationReport>(`/admin/reconciliation?provider_check=${providerCheck}`);

export const adminForgotPassword = (email: string) =>
  adminRequest<{ message: string }>('/admin/forgot-password', { method: 'POST', body: JSON.stringify({ email }) }, false);

export const adminResetPassword = (input: { email: string; code: string; newPassword: string; confirmPassword: string }) =>
  adminRequest<{ message: string }>('/admin/reset-password', { method: 'POST', body: JSON.stringify(input) }, false);

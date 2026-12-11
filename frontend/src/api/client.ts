const API_BASE_URL =
  ((import.meta as unknown as { env?: Record<string, string | undefined> }).env?.VITE_API_URL)?.replace(/\/$/, '') ||
  'http://localhost:8000/api/v1';

const TOKEN_STORAGE_KEY = 'paysplit_access_token';

export interface BackendUserResponse {
  id: string;
  full_name: string;
  email: string;
  is_email_verified: boolean;
}

export interface BackendAuthResponse {
  accessToken: string;
  user: BackendUserResponse;
}

export interface BackendMessageResponse {
  message: string;
}

export type BackendKycStatus =
  | 'NOT_STARTED'
  | 'IN_PROGRESS'
  | 'PENDING_REVIEW'
  | 'ACTION_REQUIRED'
  | 'APPROVED'
  | 'REJECTED'
  | 'RE_VERIFICATION_REQUIRED';

export interface KycStartResponse {
  sessionId: string;
  verificationUrl: string;
  status: BackendKycStatus;
}

export interface KycStatusResponse {
  status: BackendKycStatus;
  tierLabel: string;
  idType: string | null;
  last4: string | null;
  reason: string | null;
  nextStep: string;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function requestJson<T>(
  path: string,
  options: RequestInit = {},
  accessToken?: string
): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
      ...(options.headers ?? {}),
    },
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    if (typeof data?.detail === 'string') {
      detail = data.detail;
    } else if (Array.isArray(data?.detail) && data.detail[0]?.msg) {
      detail = data.detail[0].msg;
    }
    throw new ApiError(res.status, detail);
  }
  return data as T;
}

export const SESSION_EXPIRED_KEY = 'paysplit_session_expired';

let unauthorizedHandler: (() => void) | null = null;

/** The app registers this so ANY authenticated call that the server answers with 401 ends the session cleanly. */
export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

async function requestAuthenticatedJson<T>(path: string, options: RequestInit = {}): Promise<T> {
  const accessToken = getStoredAccessToken();
  if (!accessToken) {
    throw new ApiError(401, 'Please sign in again to continue.');
  }
  try {
    return await requestJson<T>(path, options, accessToken);
  } catch (err) {
    // Only when we actually HAD a token and the server refused it (expired / revoked). A missing token (e.g. the
    // local demo) is not a session expiry, so it must not sign anyone out.
    if (err instanceof ApiError && err.status === 401 && getStoredAccessToken() === accessToken) {
      unauthorizedHandler?.();
    }
    throw err;
  }
}

export function getStoredAccessToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredAccessToken(token: string | null): void {
  try {
    if (token) {
      localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage issues
  }
}

export async function registerUser(input: {
  fullName: string;
  email: string;
  password: string;
  confirmPassword: string;
}): Promise<BackendMessageResponse> {
  return requestJson<BackendMessageResponse>('/auth/register', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export async function verifyEmail(input: {
  email: string;
  code: string;
}): Promise<BackendMessageResponse> {
  return requestJson<BackendMessageResponse>('/auth/verify-email', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export async function resendVerification(input: {
  email: string;
}): Promise<BackendMessageResponse> {
  return requestJson<BackendMessageResponse>('/auth/resend-verification', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

/** Thrown by loginUser when the account has two-step verification on: finish with verifyMfaLogin. */
export class MfaRequiredError extends Error {
  challengeId: string;
  constructor(challengeId: string) {
    super('Enter the 6-digit code we emailed you.');
    this.challengeId = challengeId;
  }
}

type LoginReply = Partial<BackendAuthResponse> & { mfaRequired?: boolean; challengeId?: string };

function acceptSession(res: LoginReply): BackendAuthResponse {
  if (!res.accessToken || !res.user) throw new ApiError(500, 'Unexpected sign-in response');
  setStoredAccessToken(res.accessToken);
  return { accessToken: res.accessToken, user: res.user };
}

export async function loginUser(input: {
  email: string;
  password: string;
}): Promise<BackendAuthResponse> {
  const res = await requestJson<LoginReply>('/auth/login', {
    method: 'POST',
    body: JSON.stringify(input),
  });
  if (res.mfaRequired && res.challengeId) throw new MfaRequiredError(res.challengeId);
  return acceptSession(res);
}

export async function verifyMfaLogin(input: { challengeId: string; code: string }): Promise<BackendAuthResponse> {
  return acceptSession(await requestJson<LoginReply>('/auth/mfa/verify', { method: 'POST', body: JSON.stringify(input) }));
}

export function startKycVerification(): Promise<KycStartResponse> {
  return requestAuthenticatedJson<KycStartResponse>('/kyc/start', {
    method: 'POST',
  });
}

export function getKycStatus(): Promise<KycStatusResponse> {
  return requestAuthenticatedJson<KycStatusResponse>('/kyc/status');
}


export interface BackendWallet {
  id: string;
  name: string;
  category: string;
  description: string;
  balanceKobo: number;
  targetKobo: number | null;
  totalAllocatedKobo: number;
  totalMovedBackKobo: number;
  color: 'green' | 'red' | 'purple' | 'blue' | 'amber';
  createdAt: string;
}

export interface BackendBeneficiary {
  id: string;
  name: string;
  category: string;
  bankName: string;
  bankCode: string;
  accountNumber: string; // masked by the server
  accountName: string;
  narration: string;
  status: 'ACTIVE' | 'PAUSED';
  createdAt: string;
}

export interface Bank {
  name: string;
  code: string;
}

export interface BackendNotificationChannelPrefs {
  salaryReceived: boolean;
  splitCompleted: boolean;
  ruleSkipped: boolean;
  weeklySummary: boolean;
}

export interface BackendNotificationPrefs {
  push: BackendNotificationChannelPrefs;
  sms: BackendNotificationChannelPrefs;
  email: BackendNotificationChannelPrefs;
}

/** The fields a user may change on their own profile (everything else is server-owned). */
export interface ProfileUpdate {
  firstName?: string;
  lastName?: string;
  country?: string;
  phone?: string;
  employerName?: string;
  monthlySalaryKobo?: number;
  expectedPaydayDay?: number;
  onboardingWizardCompleted?: boolean;
}

export interface BackendBootstrapUser {
  firstName?: string;
  lastName?: string;
  country?: string;
  employerName?: string;
  monthlySalaryKobo?: number;
  expectedPaydayDay?: number;
  onboardingWizardCompleted?: boolean;
  mfaEnabled?: boolean;
  kycStatus: BackendKycStatus;
  tierLabel: string;
  phone: string;
  dvaBankName: string;
  dvaAccountNumber: string;
  dvaAccountName: string;
  dvaStatus: 'NOT_REQUESTED' | 'ACTIVE' | 'FAILED';
}

export interface BackendTransaction {
  id: string;
  reference: string;
  destinationLabel: string;
  category: string;
  kind: 'SALARY_INFLOW' | 'WALLET_SPLIT' | 'BENEFICIARY_PAYOUT' | 'WALLET_TO_SALARY';
  walletId?: string | null;
  beneficiaryId?: string | null;
  ruleId?: string | null;
  dateIso: string;
  status: 'Success' | 'Pending' | 'Failed' | 'Skipped';
  amountKobo: number;
  signedDisplayKobo: number;
  note?: string;
}

export interface BackendRule {
  id: string;
  name: string;
  priority: number;
  ruleType: 'FIXED_KOBO' | 'PERCENT_OF_SALARY';
  value: number;
  destinationType: 'WALLET' | 'BENEFICIARY';
  targetWalletId: string | null;
  beneficiaryId: string | null;
  status: 'ACTIVE' | 'PAUSED' | 'DRAFT';
  allocatedThisMonthKobo: number;
  createdAt: string;
  updatedAt: string;
}

export interface BackendBootstrap {
  user: BackendBootstrapUser;
  notificationPrefs?: BackendNotificationPrefs;
  rules: BackendRule[];
  salaryBalanceKobo: number;
  wallets: BackendWallet[];
  beneficiaries: BackendBeneficiary[];
  transactions: BackendTransaction[];
}

export interface SimulatePayInResult {
  transactionId: string;
  reference: string;
  amountKobo: number;
  salaryBalanceKobo: number;
  source: string;
  duplicate: boolean;
}

export interface DvaResult {
  status: string;
  dvaStatus: 'NOT_REQUESTED' | 'ACTIVE' | 'FAILED';
  accountNumber: string | null;
  accountName: string | null;
  bankName: string | null;
  missing: string[];
  detail: string | null;
}

export interface MoveToSalaryResult {
  transactionId: string;
  reference: string;
  amountKobo: number;
  wallet: BackendWallet;
  salaryBalanceKobo: number;
}

export function getBootstrap(): Promise<BackendBootstrap> {
  return requestAuthenticatedJson<BackendBootstrap>('/bootstrap');
}

export function createWalletApi(input: {
  name: string;
  category: string;
  targetKobo: number | null;
  color: BackendWallet['color'];
  description?: string;
}): Promise<BackendWallet> {
  return requestAuthenticatedJson<BackendWallet>('/wallets', { method: 'POST', body: JSON.stringify(input) });
}

export function updateWalletApi(
  id: string,
  patch: Partial<{ name: string; category: string; targetKobo: number | null; color: BackendWallet['color']; description: string }>,
): Promise<BackendWallet> {
  return requestAuthenticatedJson<BackendWallet>(`/wallets/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    body: JSON.stringify(patch),
  });
}

export function deleteWalletApi(id: string): Promise<unknown> {
  return requestAuthenticatedJson<unknown>(`/wallets/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

export function moveWalletToSalaryApi(id: string, amountKobo: number): Promise<MoveToSalaryResult> {
  // A fresh key per user action; a network retry of the same call cannot move money twice.
  const key = typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `k${Date.now()}${Math.random()}`;
  return requestAuthenticatedJson<MoveToSalaryResult>(`/wallets/${encodeURIComponent(id)}/move-to-salary`, {
    method: 'POST',
    headers: { 'Idempotency-Key': key.slice(0, 36) },
    body: JSON.stringify({ amountKobo }),
  });
}


export function getBanks(): Promise<Bank[]> {
  return requestAuthenticatedJson<Bank[]>('/banks');
}

export async function resolveBankAccount(accountNumber: string, bankCode: string): Promise<string> {
  const qs = new URLSearchParams({ accountNumber, bankCode });
  const res = await requestAuthenticatedJson<{ accountName: string }>(`/banks/resolve?${qs.toString()}`);
  return res.accountName;
}

export function createBeneficiaryApi(input: {
  name: string;
  category: string;
  bankName: string;
  bankCode: string;
  accountNumber: string;
  narration?: string;
}): Promise<BackendBeneficiary> {
  return requestAuthenticatedJson<BackendBeneficiary>('/beneficiaries', { method: 'POST', body: JSON.stringify(input) });
}

export function updateBeneficiaryApi(
  id: string,
  patch: Partial<{
    name: string;
    category: string;
    bankName: string;
    bankCode: string;
    accountNumber: string;
    narration: string;
    status: 'ACTIVE' | 'PAUSED';
  }>,
): Promise<BackendBeneficiary> {
  return requestAuthenticatedJson<BackendBeneficiary>(`/beneficiaries/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    body: JSON.stringify(patch),
  });
}

export function deleteBeneficiaryApi(id: string): Promise<unknown> {
  return requestAuthenticatedJson<unknown>(`/beneficiaries/${encodeURIComponent(id)}`, { method: 'DELETE' });
}


export function simulatePayInApi(amountKobo: number): Promise<SimulatePayInResult> {
  // New key per click: a network retry of the same click cannot credit twice.
  const key = typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `k${Date.now()}${Math.random()}`;
  return requestAuthenticatedJson<SimulatePayInResult>('/pay-in/simulate', {
    method: 'POST',
    headers: { 'Idempotency-Key': key.slice(0, 36) },
    body: JSON.stringify({ amountKobo }),
  });
}

export function provisionDvaApi(): Promise<DvaResult> {
  return requestAuthenticatedJson<DvaResult>('/me/dva', { method: 'POST' });
}


// ---------------------------------------------------------------- split rules (Story 8)
export function createRuleApi(input: {
  name: string;
  priority: number;
  ruleType: BackendRule['ruleType'];
  value: number;
  destinationType: BackendRule['destinationType'];
  targetWalletId?: string;
  beneficiaryId?: string;
  status: BackendRule['status'];
}): Promise<BackendRule> {
  return requestAuthenticatedJson<BackendRule>('/rules', { method: 'POST', body: JSON.stringify(input) });
}

export function updateRuleApi(
  id: string,
  patch: Partial<{ name: string; priority: number; ruleType: BackendRule['ruleType']; value: number; status: BackendRule['status'] }>,
): Promise<BackendRule> {
  return requestAuthenticatedJson<BackendRule>(`/rules/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(patch) });
}

export function deleteRuleApi(id: string): Promise<unknown> {
  return requestAuthenticatedJson<unknown>(`/rules/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

/** Send the COMPLETE list of rule ids in the desired order; the server assigns priorities 1..n. */
export function reorderRulesApi(ruleIds: string[]): Promise<BackendRule[]> {
  return requestAuthenticatedJson<BackendRule[]>('/rules/reorder', { method: 'PUT', body: JSON.stringify({ ruleIds }) });
}

// ---------------------------------------------------------------- split preview / run / history (Story 10)
export interface SplitLine {
  ruleId: string;
  ruleName: string;
  destinationType: 'WALLET' | 'BENEFICIARY';
  destinationLabel: string;
  priority: number;
  requestedKobo: number;
  actualKobo: number;
  status: string; // Planned | Skipped (preview); Success | Pending | Skipped | Failed (history)
  reason: string | null;
  availableKobo: number | null;
  transactionId: string | null;
}

export interface SplitPreview {
  baseKobo: number;
  availableKobo: number;
  lines: SplitLine[];
  totalAllocatedKobo: number;
  remainingKobo: number;
  unsplitPaymentCount: number;
  canRun: boolean;
  notes: string[];
}

export interface SplitRunResult {
  result: 'executed' | 'duplicate';
  executionId: string | null;
  status: string | null;
}

export interface SplitExecution {
  id: string;
  triggerType: 'AUTOMATIC' | 'MANUAL' | 'ADMIN_TEST';
  payCycle: string;
  salaryAmountKobo: number;
  totalWalletsKobo: number;
  totalBeneficiariesKobo: number;
  remainingKobo: number;
  status: string;
  createdAt: string;
}

export interface SplitExecutionDetail extends SplitExecution {
  items: SplitLine[];
  sourcePaymentIds: string[];
}

export function previewSplitApi(): Promise<SplitPreview> {
  return requestAuthenticatedJson<SplitPreview>('/allocations/preview');
}

export function runSplitApi(): Promise<SplitRunResult> {
  // A fresh key per click: a network retry of the same click cannot split twice.
  const key = typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `k${Date.now()}${Math.random()}`;
  return requestAuthenticatedJson<SplitRunResult>('/allocations/run', {
    method: 'POST',
    headers: { 'Idempotency-Key': key.slice(0, 36) },
  });
}

export function getSplitHistoryApi(page = 1, pageSize = 10): Promise<{ items: SplitExecution[]; total: number; page: number; pageSize: number }> {
  return requestAuthenticatedJson(`/allocations/history?page=${page}&pageSize=${pageSize}`);
}

export function getSplitExecutionApi(id: string): Promise<SplitExecutionDetail> {
  return requestAuthenticatedJson<SplitExecutionDetail>(`/allocations/history/${encodeURIComponent(id)}`);
}


// ---------------------------------------------------------------- history, receipts, statements, analytics (Story 12)
export interface ServerTransaction extends BackendTransaction {
  providerReference?: string | null;
  feeKobo?: number;
}

export interface ServerTransactionDetail extends ServerTransaction {
  source: string;
  destination: string;
  ruleName: string | null;
  executionId: string | null;
  executionStatus: string | null;
  failureReason: string | null;
  receiptAvailable: boolean;
}

export interface TransactionQuery {
  kind?: string;
  status?: string;
  q?: string;
  from?: string;
  to?: string;
  walletId?: string;
  beneficiaryId?: string;
  page?: number;
  pageSize?: number;
}

export interface CashFlowMonth {
  month: string;
  label: string;
  salaryReceivedKobo: number;
  toWalletsKobo: number;
  toBeneficiariesKobo: number;
  pendingToBeneficiariesKobo: number;
  movedBackToSalaryKobo: number;
}

export interface CashFlow {
  range: '6M' | '12M';
  months: CashFlowMonth[];
  totals: {
    salaryReceivedKobo: number;
    distributedKobo: number;
    pendingKobo: number;
    paymentsReceived: number;
    runsTotal: number;
    runsSuccessful: number;
  };
}

export interface ServerNotification {
  id: string;
  title: string;
  body: string;
  createdAt: string;
  read: boolean;
  linkTo: string | null;
}

function toQuery(params: Record<string, string | number | undefined>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== '') sp.set(k, String(v));
  }
  const text = sp.toString();
  return text ? `?${text}` : '';
}

export function listTransactionsApi(query: TransactionQuery): Promise<{ items: ServerTransaction[]; total: number; page: number; pageSize: number }> {
  return requestAuthenticatedJson(`/transactions${toQuery({ ...query })}`);
}

export function getTransactionApi(id: string): Promise<ServerTransactionDetail> {
  return requestAuthenticatedJson<ServerTransactionDetail>(`/transactions/${encodeURIComponent(id)}`);
}

export function getCashFlowApi(range: '6M' | '12M'): Promise<CashFlow> {
  return requestAuthenticatedJson<CashFlow>(`/analytics/cash-flow?range=${range}`);
}

export function markAllNotificationsReadApi(): Promise<{ updated: number }> {
  return requestAuthenticatedJson<{ updated: number }>('/notifications/read-all', { method: 'POST' });
}

/** Fetch a file (PDF/CSV) with the login token. Same expired-session handling as every other call. */
async function requestAuthenticatedBlob(path: string): Promise<{ blob: Blob; filename: string }> {
  const accessToken = getStoredAccessToken();
  if (!accessToken) throw new ApiError(401, 'Please sign in again to continue.');
  const res = await fetch(`${API_BASE_URL}${path}`, { headers: { Authorization: `Bearer ${accessToken}` } });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (typeof data?.detail === 'string') detail = data.detail;
    } catch {
      /* not JSON */
    }
    if (res.status === 401 && getStoredAccessToken() === accessToken) unauthorizedHandler?.();
    throw new ApiError(res.status, detail);
  }
  const header = res.headers.get('Content-Disposition') ?? '';
  const match = /filename="?([^";]+)"?/i.exec(header);
  return { blob: await res.blob(), filename: match?.[1] ?? 'download' };
}

export const downloadReceiptApi = (id: string) => requestAuthenticatedBlob(`/transactions/${encodeURIComponent(id)}/receipt.pdf`);

export const downloadStatementApi = (format: 'csv' | 'pdf', from?: string, to?: string) =>
  requestAuthenticatedBlob(`/statements/export${toQuery({ format, from, to })}`);

export function updateProfileApi(patch: ProfileUpdate): Promise<BackendBootstrapUser> {
  return requestAuthenticatedJson<BackendBootstrapUser>('/me', { method: 'PATCH', body: JSON.stringify(patch) });
}

export function updateNotificationPrefsApi(prefs: BackendNotificationPrefs): Promise<BackendNotificationPrefs> {
  return requestAuthenticatedJson<BackendNotificationPrefs>('/me/notifications/prefs', {
    method: 'PUT',
    body: JSON.stringify(prefs),
  });
}

export function changePasswordApi(input: { currentPassword: string; newPassword: string }): Promise<{ message: string }> {
  return requestAuthenticatedJson<{ message: string }>('/me/change-password', {
    method: 'POST',
    body: JSON.stringify(input),
  });
}

export const startMfaApi = () => requestAuthenticatedJson<{ challengeId: string }>('/me/mfa/start', { method: 'POST' });

export const confirmMfaApi = (challengeId: string, code: string) =>
  requestAuthenticatedJson<BackendMessageResponse>('/me/mfa/confirm', { method: 'POST', body: JSON.stringify({ challengeId, code }) });

export const disableMfaApi = (password: string) =>
  requestAuthenticatedJson<BackendMessageResponse>('/me/mfa/disable', { method: 'POST', body: JSON.stringify({ password }) });

/** Public: ask for a password-reset code. The answer is always the same, whether or not the email has an account. */
export function forgotPasswordApi(email: string): Promise<BackendMessageResponse> {
  return requestJson<BackendMessageResponse>('/auth/forgot-password', { method: 'POST', body: JSON.stringify({ email }) });
}

export function resetPasswordApi(input: {
  email: string;
  code: string;
  newPassword: string;
  confirmPassword: string;
}): Promise<BackendMessageResponse> {
  return requestJson<BackendMessageResponse>('/auth/reset-password', { method: 'POST', body: JSON.stringify(input) });
}

/** The caller's own data as a JSON file (scope: data export). */
export const exportMyDataApi = () => requestAuthenticatedBlob('/me/export');

export function closeAccountApi(password: string): Promise<BackendMessageResponse> {
  return requestAuthenticatedJson<BackendMessageResponse>('/me/close', { method: 'POST', body: JSON.stringify({ password }) });
}

/** Keep only the keys the server lets a user edit (the page also passes local-only KYC/display fields). */
export function pickEditableProfileFields(patch: Record<string, unknown>): ProfileUpdate {
  const keys: (keyof ProfileUpdate)[] = [
    'firstName', 'lastName', 'country', 'phone', 'employerName',
    'monthlySalaryKobo', 'expectedPaydayDay', 'onboardingWizardCompleted',
  ];
  const out: Record<string, unknown> = {};
  for (const key of keys) if (patch[key] !== undefined) out[key] = patch[key];
  return out as ProfileUpdate;
}

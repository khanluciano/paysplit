import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import {
  ApiError,
  BackendBeneficiary,
  BackendRule,
  BackendTransaction,
  BackendUserResponse,
  createBeneficiaryApi,
  createRuleApi,
  createWalletApi,
  deleteBeneficiaryApi,
  deleteRuleApi,
  deleteWalletApi,
  getSplitExecutionApi,
  SplitLine,
  getBootstrap,
  pickEditableProfileFields,
  updateNotificationPrefsApi,
  updateProfileApi,
  getStoredAccessToken,
  loginUser,
  verifyMfaLogin,
  type BackendAuthResponse,
  markAllNotificationsReadApi,
  moveWalletToSalaryApi,
  reorderRulesApi,
  runSplitApi,
  setStoredAccessToken,
  setUnauthorizedHandler,
  SESSION_EXPIRED_KEY,
  simulatePayInApi,
  updateRuleApi,
  updateBeneficiaryApi,
  updateWalletApi,
} from '../api/client';
import {
  AppPersistedState,
  clearPersistedState,
  createBlankState,
  createNewUserState,
  createVerifiedDemoState,
  DEMO_ENABLED,
  loadPersistedState,
  savePersistedState,
} from '../api/demoStore';
import { AllocationPlan, buildAllocationPlan } from '../lib/allocationEngine';
import { formatKobo, formatOrdinalDay } from '../lib/money';
import {
  Beneficiary,
  LedgerTransaction,
  NotificationPreferences,
  RuleStatus,
  RuleType,
  SplitRule,
  UserProfile,
  Wallet,
  WalletColor,
} from '../types/paysplit';

interface CreateWalletInput {
  name: string;
  category: string;
  targetKobo: number | null;
  color: WalletColor;
  description?: string;
}

interface CreateBeneficiaryInput {
  name: string;
  bankName: string;
  bankCode?: string; // required with a real session (from the bank directory)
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
  /** Real sessions: what the server did (the demo mock fills `plan` instead). */
  serverStatus?: string;
  allocatedKobo?: number;
  duplicate?: boolean;
  /** Real sessions: every rule's outcome (Success / Pending / Failed / Skipped) for the result screen. */
  lines?: SplitLine[];
  plan?: AllocationPlan;
  createdTransactions?: LedgerTransaction[];
}

interface AppContextValue {
  state: AppPersistedState;
  totalInWalletsKobo: number;
  plannedAllocation: AllocationPlan;
  unreadNotificationsCount: number;
  // Auth
  loginDemo: (email?: string) => void;
  backendUnavailable: boolean;
  loginWithBackend: (input: { email: string; password: string }) => Promise<BackendUserResponse>;
  completeMfaLogin: (input: { challengeId: string; code: string }) => Promise<BackendUserResponse>;
  registerAccount: (input: { firstName: string; lastName: string; email: string; phone?: string }) => void;
  logout: () => void;
  resetDemoData: () => void;
  // Profile & KYC
  updateProfile: (patch: Partial<UserProfile>) => void;
  updateNotificationPrefs: (prefs: NotificationPreferences) => void;
  completeSetupWizard: (patch?: Partial<UserProfile>) => void;
  // Wallets
  createWallet: (input: CreateWalletInput) => Promise<Wallet>;
  updateWallet: (walletId: string, patch: Partial<CreateWalletInput>) => Promise<void>;
  deleteWallet: (walletId: string) => Promise<{ ok: boolean; error?: string }>;
  moveWalletToSalary: (walletId: string, amountKobo: number) => Promise<{ ok: boolean; error?: string }>;
  // Beneficiaries
  createBeneficiary: (input: CreateBeneficiaryInput) => Promise<Beneficiary>;
  updateBeneficiary: (
    id: string,
    patch: Partial<Beneficiary> & { accountNumber?: string; bankCode?: string },
  ) => Promise<void>;
  deleteBeneficiary: (id: string) => Promise<{ ok: boolean; error?: string }>;
  // Split Rules
  saveRule: (input: SaveRuleInput) => Promise<SplitRule>;
  toggleRuleStatus: (ruleId: string, status?: RuleStatus) => Promise<{ ok: boolean; error?: string }>;
  moveRulePriority: (ruleId: string, direction: 'up' | 'down') => Promise<{ ok: boolean; error?: string }>;
  deleteRule: (ruleId: string) => Promise<{ ok: boolean; error?: string }>;
  // Pay-in & Split execution
  simulateSalaryPayIn: (params: {
    amountKobo: number;
    employerName?: string;
    autoSplit?: boolean;
  }) => Promise<SimulatePayInResult>;
  /** Re-read balances, wallets, transactions and the dedicated account from the server (real sessions only). */
  refreshFromServer: () => Promise<void>;
  executeSplitRun: (customAmountKobo?: number) => Promise<RunSplitResult>;
  // Notifications
  markAllNotificationsRead: () => void;
}

const AppStateContext = createContext<AppContextValue | undefined>(undefined);

function fromBackendRule(r: BackendRule): SplitRule {
  return {
    id: r.id,
    name: r.name,
    priority: r.priority,
    ruleType: r.ruleType,
    value: r.value,
    destinationType: r.destinationType,
    targetWalletId: r.targetWalletId ?? undefined,
    beneficiaryId: r.beneficiaryId ?? undefined,
    status: r.status,
    allocatedThisMonthKobo: r.allocatedThisMonthKobo,
    createdAt: r.createdAt,
    updatedAt: r.updatedAt,
  };
}

function fromBackendTransaction(t: BackendTransaction): LedgerTransaction {
  return {
    id: t.id,
    reference: t.reference,
    destinationLabel: t.destinationLabel,
    category: t.category,
    kind: t.kind,
    walletId: t.walletId ?? undefined,
    beneficiaryId: t.beneficiaryId ?? undefined,
    ruleId: t.ruleId ?? undefined,
    dateIso: t.dateIso,
    status: t.status,
    amountKobo: t.amountKobo,
    signedDisplayKobo: t.signedDisplayKobo,
    note: t.note,
  };
}

function fromBackendBeneficiary(b: BackendBeneficiary, paydayDay: number): Beneficiary {
  return {
    id: b.id,
    name: b.name,
    bankName: b.bankName,
    bankCode: b.bankCode,
    accountNumber: b.accountNumber,
    accountName: b.accountName,
    category: b.category,
    status: b.status,
    nextSplitLabel: formatOrdinalDay(paydayDay),
    totalSentKobo: 0,
    createdAt: b.createdAt,
  };
}

function makeRef(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  const rand = String(Math.floor(1000 + Math.random() * 9000));
  return `PAY-${y}${m}${d}-${rand}`;
}

export const AppStateProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [state, setState] = useState<AppPersistedState>(() => {
    if (DEMO_ENABLED) return loadPersistedState();
    clearPersistedState();
    return createBlankState(Boolean(getStoredAccessToken()));
  });
  const [backendUnavailable, setBackendUnavailable] = useState(false);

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

  const loginDemo = (email?: string) => {
    setStoredAccessToken(null);
    setState((prev) => {
      if (email && email.trim().toLowerCase() === prev.user.email.toLowerCase()) {
        return { ...prev, isAuthenticated: true };
      }
      const demo = createVerifiedDemoState();
      if (email && email.trim()) {
        demo.user.email = email.trim();
      }
      return { ...demo, isAuthenticated: true };
    });
  };

  const loginWithBackend = async (input: {
    email: string;
    password: string;
  }): Promise<BackendUserResponse> => {
    return applyAuth(await loginUser(input));
  };

  const completeMfaLogin = async (input: { challengeId: string; code: string }): Promise<BackendUserResponse> =>
    applyAuth(await verifyMfaLogin(input));

  const applyAuth = (authRes: BackendAuthResponse): BackendUserResponse => {
    const nameParts = authRes.user.full_name.trim().split(/\s+/);
    const firstName = nameParts[0] || 'PaySplit';
    const lastName = nameParts.slice(1).join(' ') || 'User';

    setState((prev) => {
      if (prev.user.email.toLowerCase() === authRes.user.email.toLowerCase()) {
        return {
          ...prev,
          isAuthenticated: true,
          user: {
            ...prev.user,
            id: authRes.user.id,
            firstName,
            lastName,
            email: authRes.user.email,
          },
        };
      }
      const fresh = DEMO_ENABLED
        ? createNewUserState({ firstName, lastName, email: authRes.user.email })
        : createBlankState(true); // never show a made-up account number while the real one loads
      fresh.user.id = authRes.user.id;
      fresh.user.firstName = firstName;
      fresh.user.lastName = lastName;
      fresh.user.email = authRes.user.email;
      return fresh;
    });
    return authRes.user;
  };

  const registerAccount = (input: {
    firstName: string;
    lastName: string;
    email: string;
    phone?: string;
  }) => {
    setState(createNewUserState(input));
  };

  const logout = () => {
    setStoredAccessToken(null);
    setBackendUnavailable(false);
    // Real sessions: drop every trace of the account from memory too. Demo mode keeps its local copy.
    setState((prev) => (DEMO_ENABLED ? { ...prev, isAuthenticated: false } : createBlankState(false)));
  };

  const resetDemoData = () => {
    setStoredAccessToken(null);
    setState(createVerifiedDemoState());
  };

  const lastBootRef = useRef('');
  const hydrateFromBackendRef = useRef<() => Promise<void>>(async () => {});

  // Saved on the server for a real session (optimistic: the screen updates at once; a failed save re-syncs from the server).
  const resyncFromBackend = useCallback(() => {
    lastBootRef.current = '';
    void hydrateFromBackendRef.current();
  }, []);

  const updateProfile = useCallback((patch: Partial<UserProfile>) => {
    setState((prev) => ({
      ...prev,
      user: { ...prev.user, ...patch },
    }));
    if (!getStoredAccessToken()) return;
    const editable = pickEditableProfileFields(patch as Record<string, unknown>);
    if (Object.keys(editable).length === 0) return;
    updateProfileApi(editable).catch(resyncFromBackend);
  }, [resyncFromBackend]);

  const updateNotificationPrefs = (prefs: NotificationPreferences) => {
    setState((prev) => ({ ...prev, notificationPrefs: prefs }));
    if (getStoredAccessToken()) updateNotificationPrefsApi(prefs).catch(resyncFromBackend);
  };

  const completeSetupWizard = (patch?: Partial<UserProfile>) => {
    if (getStoredAccessToken()) {
      updateProfileApi({ ...pickEditableProfileFields((patch ?? {}) as Record<string, unknown>), onboardingWizardCompleted: true })
        .catch(resyncFromBackend);
    }
    setState((prev) => ({
      ...prev,
      user: {
        ...prev.user,
        ...patch,
        onboardingWizardCompleted: true,
      },
    }));
  };

  const createWalletLocal = (input: CreateWalletInput): Wallet => {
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

  const updateWalletLocal = (walletId: string, patch: Partial<CreateWalletInput>) => {
    setState((prev) => ({
      ...prev,
      wallets: prev.wallets.map((w) => (w.id === walletId ? { ...w, ...patch } : w)),
    }));
  };

  const deleteWalletLocal = (walletId: string) => {
    const target = state.wallets.find((w) => w.id === walletId);
    if (!target) return { ok: false, error: 'Wallet not found' };
    if (target.balanceKobo > 0) {
      return {
        ok: false,
        error: `This wallet still holds ${formatKobo(target.balanceKobo)}. Move funds back to your Salary Account before deleting it.`,
      };
    }
    setState((prev) => ({
      ...prev,
      wallets: prev.wallets.filter((w) => w.id !== walletId),
      rules: prev.rules.filter((r) => r.targetWalletId !== walletId),
    }));
    return { ok: true };
  };

  const moveWalletToSalaryLocal = (walletId: string, amountKobo: number) => {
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

  // With a real backend session the API is the source of truth; demo mode keeps the local mock.
  const hydrateFromBackend = useCallback(async () => {
    try {
      const boot = await getBootstrap();
      // The 15-second refresh must be invisible when nothing changed: a new copy of identical data would still
      // re-render everything (and used to reset forms the user was typing in).
      const snapshot = JSON.stringify(boot);
      if (snapshot === lastBootRef.current) return;
      lastBootRef.current = snapshot;
      setState((prev) => ({
        ...prev,
        wallets: boot.wallets,
        salaryBalanceKobo: boot.salaryBalanceKobo,
        beneficiaries: (boot.beneficiaries ?? []).map((b) => fromBackendBeneficiary(b, prev.user.expectedPaydayDay)),
        transactions: (boot.transactions ?? []).map(fromBackendTransaction),
        rules: (boot.rules ?? []).map(fromBackendRule),
        // Only server-owned fields; profile edits that are still local-only stay untouched.
        user: boot.user
          ? {
              ...prev.user,
              kycStatus: boot.user.kycStatus === 'APPROVED' ? 'VERIFIED' : 'UNVERIFIED',
              tierLabel: boot.user.tierLabel || prev.user.tierLabel,
              dvaBankName: boot.user.dvaBankName,
              dvaAccountNumber: boot.user.dvaAccountNumber,
              dvaAccountName: boot.user.dvaAccountName,
              dvaStatus: boot.user.dvaStatus,
              ...(boot.user.firstName !== undefined ? { firstName: boot.user.firstName } : {}),
              ...(boot.user.lastName !== undefined ? { lastName: boot.user.lastName } : {}),
              ...(boot.user.country !== undefined ? { country: boot.user.country } : {}),
              phone: boot.user.phone ?? prev.user.phone,
              ...(boot.user.employerName !== undefined ? { employerName: boot.user.employerName } : {}),
              ...(boot.user.monthlySalaryKobo !== undefined ? { monthlySalaryKobo: boot.user.monthlySalaryKobo } : {}),
              ...(boot.user.expectedPaydayDay !== undefined ? { expectedPaydayDay: boot.user.expectedPaydayDay } : {}),
              ...(boot.user.onboardingWizardCompleted !== undefined
                ? { onboardingWizardCompleted: boot.user.onboardingWizardCompleted }
                : {}),
              ...(boot.user.mfaEnabled !== undefined ? { mfaEnabled: boot.user.mfaEnabled } : {}),
            }
          : prev.user,
        notificationPrefs: boot.notificationPrefs ?? prev.notificationPrefs,
      }));
      setBackendUnavailable(false);
    } catch (err) {
      // A 401 is handled by the session-expiry handler; anything else means we could not reach the API, and the
      // screen must say so instead of quietly showing numbers that may be out of date.
      if (!(err instanceof ApiError && err.status === 401)) setBackendUnavailable(true);
    }
  }, []);
  hydrateFromBackendRef.current = hydrateFromBackend;

  useEffect(() => {
    lastBootRef.current = ''; // a new session must always load fresh data, never "skip as unchanged"
    if (state.isAuthenticated && getStoredAccessToken()) {
      void hydrateFromBackend();
    }
  }, [state.isAuthenticated, hydrateFromBackend]);

  // The server rejected our token (expired or revoked): end the session once, cleanly, and say why on the sign-in page.
  useEffect(() => {
    setUnauthorizedHandler(() => {
      setStoredAccessToken(null);
      try {
        sessionStorage.setItem(SESSION_EXPIRED_KEY, '1');
      } catch {
        /* storage unavailable */
      }
      setState((prev) => (prev.isAuthenticated ? { ...prev, isAuthenticated: false } : prev));
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  // A real bank payment arrives by webhook, not from this browser, so look for it periodically
  // (only while the tab is visible) and whenever the user returns to the tab.
  useEffect(() => {
    if (!state.isAuthenticated || !getStoredAccessToken()) return undefined;
    const refresh = () => {
      if (document.visibilityState === 'visible' && getStoredAccessToken()) void hydrateFromBackend();
    };
    const timer = window.setInterval(refresh, 15000);
    document.addEventListener('visibilitychange', refresh);
    window.addEventListener('focus', refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('focus', refresh);
    };
  }, [state.isAuthenticated, hydrateFromBackend]);

  const errorMessage = (err: unknown, fallback: string) => (err instanceof ApiError || err instanceof Error ? err.message : fallback);

  const createWallet = async (input: CreateWalletInput): Promise<Wallet> => {
    if (!getStoredAccessToken()) return createWalletLocal(input);
    const wallet = await createWalletApi({
      name: input.name.trim(),
      category: input.category,
      targetKobo: input.targetKobo,
      color: input.color,
      description: input.description?.trim() ?? '',
    });
    setState((prev) => ({ ...prev, wallets: [...prev.wallets, wallet] }));
    return wallet;
  };

  const updateWallet = async (walletId: string, patch: Partial<CreateWalletInput>): Promise<void> => {
    if (!getStoredAccessToken()) return updateWalletLocal(walletId, patch);
    const wallet = await updateWalletApi(walletId, {
      ...patch,
      ...(patch.name !== undefined ? { name: patch.name.trim() } : {}),
    });
    setState((prev) => ({ ...prev, wallets: prev.wallets.map((w) => (w.id === walletId ? wallet : w)) }));
  };

  const deleteWallet = async (walletId: string): Promise<{ ok: boolean; error?: string }> => {
    if (!getStoredAccessToken()) return deleteWalletLocal(walletId);
    try {
      await deleteWalletApi(walletId);
    } catch (err) {
      return { ok: false, error: errorMessage(err, 'Could not delete wallet') };
    }
    setState((prev) => ({
      ...prev,
      wallets: prev.wallets.filter((w) => w.id !== walletId),
      rules: prev.rules.filter((r) => r.targetWalletId !== walletId),
    }));
    return { ok: true };
  };

  const moveWalletToSalary = async (walletId: string, amountKobo: number): Promise<{ ok: boolean; error?: string }> => {
    if (!getStoredAccessToken()) return moveWalletToSalaryLocal(walletId, amountKobo);
    if (!Number.isInteger(amountKobo) || amountKobo <= 0) return { ok: false, error: 'Amount must be greater than zero' };
    try {
      const res = await moveWalletToSalaryApi(walletId, amountKobo);
      const tx: LedgerTransaction = {
        id: res.transactionId,
        reference: res.reference,
        destinationLabel: `${res.wallet.name} → Salary Account`,
        category: res.wallet.category,
        kind: 'WALLET_TO_SALARY',
        walletId: res.wallet.id,
        dateIso: new Date().toISOString(),
        status: 'Success',
        amountKobo: res.amountKobo,
        signedDisplayKobo: res.amountKobo,
        note: `Moved ${formatKobo(res.amountKobo)} from ${res.wallet.name} back to Salary Account`,
      };
      setState((prev) => ({
        ...prev,
        salaryBalanceKobo: res.salaryBalanceKobo,
        wallets: prev.wallets.map((w) => (w.id === walletId ? res.wallet : w)),
        transactions: [tx, ...prev.transactions],
      }));
      return { ok: true };
    } catch (err) {
      return { ok: false, error: errorMessage(err, 'Could not move funds') };
    }
  };

  const createBeneficiaryLocal = (input: CreateBeneficiaryInput): Beneficiary => {
    const ben: Beneficiary = {
      id: `ben_${Date.now()}`,
      name: input.name.trim(),
      bankName: input.bankName,
      accountNumber: input.accountNumber.trim(),
      category: input.category,
      status: 'ACTIVE',
      nextSplitLabel: formatOrdinalDay(state.user.expectedPaydayDay),
      totalSentKobo: 0,
      createdAt: new Date().toISOString(),
    };
    setState((prev) => ({
      ...prev,
      beneficiaries: [ben, ...prev.beneficiaries],
    }));
    return ben;
  };

  const updateBeneficiaryLocal = (id: string, patch: Partial<Beneficiary>) => {
    setState((prev) => ({
      ...prev,
      beneficiaries: prev.beneficiaries.map((b) => (b.id === id ? { ...b, ...patch } : b)),
    }));
  };

  const deleteBeneficiaryLocal = (id: string) => {
    setState((prev) => ({
      ...prev,
      beneficiaries: prev.beneficiaries.filter((b) => b.id !== id),
      rules: prev.rules.filter((r) => r.beneficiaryId !== id),
    }));
  };

  const createBeneficiary = async (input: CreateBeneficiaryInput): Promise<Beneficiary> => {
    if (!getStoredAccessToken()) return createBeneficiaryLocal(input);
    if (!input.bankCode) throw new Error('Select a bank from the list');
    const saved = await createBeneficiaryApi({
      name: input.name.trim(),
      category: input.category,
      bankName: input.bankName,
      bankCode: input.bankCode,
      accountNumber: input.accountNumber.trim(),
    });
    const ben = fromBackendBeneficiary(saved, state.user.expectedPaydayDay);
    setState((prev) => ({ ...prev, beneficiaries: [...prev.beneficiaries, ben] }));
    return ben;
  };

  const updateBeneficiary = async (
    id: string,
    patch: Partial<Beneficiary> & { accountNumber?: string; bankCode?: string },
  ): Promise<void> => {
    if (!getStoredAccessToken()) return updateBeneficiaryLocal(id, patch);
    const saved = await updateBeneficiaryApi(id, {
      ...(patch.name !== undefined ? { name: patch.name.trim() } : {}),
      ...(patch.category !== undefined ? { category: patch.category } : {}),
      ...(patch.bankName !== undefined ? { bankName: patch.bankName } : {}),
      ...(patch.bankCode !== undefined ? { bankCode: patch.bankCode } : {}),
      ...(patch.accountNumber !== undefined ? { accountNumber: patch.accountNumber } : {}),
      ...(patch.status !== undefined ? { status: patch.status } : {}),
    });
    const ben = fromBackendBeneficiary(saved, state.user.expectedPaydayDay);
    setState((prev) => ({ ...prev, beneficiaries: prev.beneficiaries.map((b) => (b.id === id ? { ...b, ...ben } : b)) }));
  };

  const deleteBeneficiary = async (id: string): Promise<{ ok: boolean; error?: string }> => {
    if (!getStoredAccessToken()) {
      deleteBeneficiaryLocal(id);
      return { ok: true };
    }
    try {
      await deleteBeneficiaryApi(id);
    } catch (err) {
      return { ok: false, error: errorMessage(err, 'Could not delete beneficiary') };
    }
    deleteBeneficiaryLocal(id);
    return { ok: true };
  };

  const saveRuleLocal = (input: SaveRuleInput): SplitRule => {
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

  const toggleRuleStatusLocal = (ruleId: string, status?: RuleStatus) => {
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

  const moveRulePriorityLocal = (ruleId: string, direction: 'up' | 'down') => {
    setState((prev) => {
      const sorted = [...prev.rules].sort(
        (a, b) => a.priority - b.priority || a.createdAt.localeCompare(b.createdAt)
      );
      const index = sorted.findIndex((r) => r.id === ruleId);
      if (index === -1) return prev;
      const targetIndex = direction === 'up' ? index - 1 : index + 1;
      if (targetIndex < 0 || targetIndex >= sorted.length) return prev;

      const reordered = [...sorted];
      const [moved] = reordered.splice(index, 1);
      reordered.splice(targetIndex, 0, moved);

      const nowIso = new Date().toISOString();
      return {
        ...prev,
        rules: reordered.map((r, idx) => ({
          ...r,
          priority: idx + 1,
          updatedAt: r.id === ruleId || r.priority !== idx + 1 ? nowIso : r.updatedAt,
        })),
      };
    });
  };

  const deleteRuleLocal = (ruleId: string) => {
    setState((prev) => ({
      ...prev,
      rules: prev.rules.filter((r) => r.id !== ruleId),
    }));
  };

  const orderedRules = () =>
    [...state.rules].sort((a, b) => a.priority - b.priority || a.createdAt.localeCompare(b.createdAt));

  const saveRule = async (input: SaveRuleInput): Promise<SplitRule> => {
    if (!getStoredAccessToken()) return saveRuleLocal(input);
    const priority = Math.min(10, Math.max(1, Math.trunc(input.priority) || 1));
    const name = input.name.trim();
    let saved: BackendRule;
    if (input.id) {
      const existing = state.rules.find((r) => r.id === input.id);
      const wallet = input.destinationType === 'WALLET' ? input.targetWalletId : undefined;
      const beneficiary = input.destinationType === 'BENEFICIARY' ? input.beneficiaryId : undefined;
      if (
        existing &&
        (existing.destinationType !== input.destinationType ||
          existing.targetWalletId !== wallet ||
          existing.beneficiaryId !== beneficiary)
      ) {
        throw new Error('A rule\'s destination cannot be changed. Delete this rule and create a new one for the other destination.');
      }
      saved = await updateRuleApi(input.id, { name, priority, ruleType: input.ruleType, value: input.value });
    } else {
      saved = await createRuleApi({
        name,
        priority,
        ruleType: input.ruleType,
        value: input.value,
        destinationType: input.destinationType,
        targetWalletId: input.destinationType === 'WALLET' ? input.targetWalletId : undefined,
        beneficiaryId: input.destinationType === 'BENEFICIARY' ? input.beneficiaryId : undefined,
        // Before identity verification a rule can only be saved as a draft (the server enforces this too).
        status: state.user.kycStatus === 'VERIFIED' ? 'ACTIVE' : 'DRAFT',
      });
    }
    const rule = fromBackendRule(saved);
    setState((prev) => ({
      ...prev,
      rules: input.id ? prev.rules.map((r) => (r.id === input.id ? rule : r)) : [...prev.rules, rule],
    }));
    return rule;
  };

  const toggleRuleStatus = async (ruleId: string, status?: RuleStatus): Promise<{ ok: boolean; error?: string }> => {
    if (!getStoredAccessToken()) {
      toggleRuleStatusLocal(ruleId, status);
      return { ok: true };
    }
    const rule = state.rules.find((r) => r.id === ruleId);
    if (!rule) return { ok: false, error: 'Rule not found' };
    const next: RuleStatus = status ?? (rule.status === 'ACTIVE' ? 'PAUSED' : 'ACTIVE');
    try {
      const saved = fromBackendRule(await updateRuleApi(ruleId, { status: next }));
      setState((prev) => ({ ...prev, rules: prev.rules.map((r) => (r.id === ruleId ? saved : r)) }));
      return { ok: true };
    } catch (err) {
      return { ok: false, error: errorMessage(err, 'Could not update the rule') };
    }
  };

  const moveRulePriority = async (ruleId: string, direction: 'up' | 'down'): Promise<{ ok: boolean; error?: string }> => {
    if (!getStoredAccessToken()) {
      moveRulePriorityLocal(ruleId, direction);
      return { ok: true };
    }
    const sorted = orderedRules();
    const index = sorted.findIndex((r) => r.id === ruleId);
    const target = direction === 'up' ? index - 1 : index + 1;
    if (index === -1 || target < 0 || target >= sorted.length) return { ok: true };
    const ids = sorted.map((r) => r.id);
    [ids[index], ids[target]] = [ids[target], ids[index]];
    try {
      const reordered = (await reorderRulesApi(ids)).map(fromBackendRule);
      setState((prev) => ({ ...prev, rules: reordered }));
      return { ok: true };
    } catch (err) {
      return { ok: false, error: errorMessage(err, 'Could not reorder the rules') };
    }
  };

  const deleteRule = async (ruleId: string): Promise<{ ok: boolean; error?: string }> => {
    if (!getStoredAccessToken()) {
      deleteRuleLocal(ruleId);
      return { ok: true };
    }
    try {
      await deleteRuleApi(ruleId);
    } catch (err) {
      return { ok: false, error: errorMessage(err, 'Could not delete the rule') };
    }
    setState((prev) => ({ ...prev, rules: prev.rules.filter((r) => r.id !== ruleId) }));
    return { ok: true };
  };

  const executeSplitRun = async (customAmountKobo?: number): Promise<RunSplitResult> => {
    if (!getStoredAccessToken()) return executeSplitRunLocal(customAmountKobo);
    // Real session: the server decides what to split (your unsplit salary) and does it atomically.
    try {
      const run = await runSplitApi();
      let allocated = 0;
      let lines: SplitLine[] | undefined;
      if (run.executionId) {
        const detail = await getSplitExecutionApi(run.executionId);
        lines = detail.items;
        // Only money that actually moved or is in flight counts; skipped and failed lines did not allocate anything.
        allocated = detail.items.filter((i) => i.status === 'Success' || i.status === 'Pending').reduce((sum, i) => sum + i.actualKobo, 0);
      }
      await hydrateFromBackend();
      return { ok: true, serverStatus: run.status ?? undefined, allocatedKobo: allocated, duplicate: run.result === 'duplicate', lines };
    } catch (err) {
      return { ok: false, error: errorMessage(err, 'Split run failed') };
    }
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

  const simulateSalaryPayInLocal = ({
    amountKobo,
    employerName,
    autoSplit = false,
  }: {
    amountKobo: number;
    employerName?: string;
    autoSplit?: boolean;
  }): SimulatePayInResult => {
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

  const simulateSalaryPayIn: AppContextValue['simulateSalaryPayIn'] = async (params) => {
    if (!getStoredAccessToken()) return simulateSalaryPayInLocal(params);
    // Real session: the server credits the ledger. (Automatic split arrives with the split engine.)
    const res = await simulatePayInApi(params.amountKobo);
    await hydrateFromBackend();
    return {
      transaction: {
        id: res.transactionId,
        reference: res.reference,
        destinationLabel: 'Salary Account',
        category: 'Salary',
        kind: 'SALARY_INFLOW',
        dateIso: new Date().toISOString(),
        status: 'Success',
        amountKobo: res.amountKobo,
        signedDisplayKobo: res.amountKobo,
        note: 'Sandbox simulation - not a live salary receipt',
      },
    };
  };

  const executeSplitRunLocal = (customAmountKobo?: number): RunSplitResult => {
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
    if (getStoredAccessToken()) {
      // Persist it, so the next refresh does not bring the unread dots back.
      void markAllNotificationsReadApi().catch(() => undefined);
    }
  };

  const value: AppContextValue = {
    state,
    totalInWalletsKobo,
    plannedAllocation,
    unreadNotificationsCount,
    loginDemo,
    backendUnavailable,
    loginWithBackend,
    completeMfaLogin,
    registerAccount,
    logout,
    resetDemoData,
    updateProfile,
    updateNotificationPrefs,
    completeSetupWizard,
    createWallet,
    updateWallet,
    deleteWallet,
    moveWalletToSalary,
    createBeneficiary,
    updateBeneficiary,
    deleteBeneficiary,
    saveRule,
    toggleRuleStatus,
    moveRulePriority,
    deleteRule,
    simulateSalaryPayIn,
    refreshFromServer: hydrateFromBackend,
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

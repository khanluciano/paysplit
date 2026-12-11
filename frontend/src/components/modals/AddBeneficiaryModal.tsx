import React, { useEffect, useMemo, useState } from 'react';
import { Bank, getBanks, getStoredAccessToken, resolveBankAccount } from '../../api/client';
import { useAppState } from '../../context/AppStateContext';
import { Beneficiary } from '../../types/paysplit';
import { CategoryCombobox } from '../CategoryCombobox';
import { ModalShell } from './ModalShell';
import { SplitRuleModal } from './SplitRuleModal';

interface AddBeneficiaryModalProps {
  open: boolean;
  onClose: () => void;
  editingBeneficiary?: Beneficiary | null;
}

const BANKS = [
  'GTBank PLC',
  'Zenith Bank PLC',
  'Access Bank PLC',
  'UBA PLC',
  'First Bank of Nigeria',
  'Providus Bank',
  'Kuda Microfinance Bank',
  'OPay Digital Services',
];

const DEFAULT_BENEFICIARY_CATEGORIES = [
  'Family Support',
  'Rent & Housing',
  'Food & Drinks',
  'Utilities',
  'Loan / Mortgage',
  'Other',
];

export const AddBeneficiaryModal: React.FC<AddBeneficiaryModalProps> = ({
  open,
  onClose,
  editingBeneficiary,
}) => {
  const { state, createBeneficiary, updateBeneficiary } = useAppState();
  const [createRuleAfter, setCreateRuleAfter] = useState(false);
  const [ruleForBeneficiaryId, setRuleForBeneficiaryId] = useState<string | null>(null);
  const real = Boolean(getStoredAccessToken());
  const [name, setName] = useState('');
  const [bankName, setBankName] = useState(BANKS[0]);
  const [bankCode, setBankCode] = useState('');
  const [banks, setBanks] = useState<Bank[]>([]);
  const [banksError, setBanksError] = useState<string | null>(null);
  const [accountNumber, setAccountNumber] = useState('');
  const [category, setCategory] = useState(DEFAULT_BENEFICIARY_CATEGORIES[0]);
  const [lookup, setLookup] = useState<{ state: 'idle' | 'loading' | 'ok' | 'error'; name?: string; error?: string }>({
    state: 'idle',
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const categorySuggestions = useMemo(
    () => [...DEFAULT_BENEFICIARY_CATEGORIES, ...state.beneficiaries.map((b) => b.category)],
    [state.beneficiaries]
  );

  useEffect(() => {
    if (editingBeneficiary) {
      setName(editingBeneficiary.name);
      setBankName(editingBeneficiary.bankName);
      setBankCode(editingBeneficiary.bankCode ?? '');
      // With a real session the server only ever returns a masked number; re-enter it to change it.
      setAccountNumber(real ? '' : editingBeneficiary.accountNumber);
      setCategory(editingBeneficiary.category);
    } else {
      setName('');
      setBankName(BANKS[0]);
      setBankCode('');
      setAccountNumber('');
      setCategory(DEFAULT_BENEFICIARY_CATEGORIES[0]);
    }
    setLookup({ state: 'idle' });
    setError(null);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editingBeneficiary?.id, open, real]);

  useEffect(() => {
    if (!open || !real) return undefined;
    let cancelled = false;
    setBanksError(null);
    getBanks()
      .then((list) => {
        if (cancelled) return;
        setBanks(list);
        if (!editingBeneficiary && list.length > 0) {
          setBankCode((prev) => prev || list[0].code);
          setBankName((prev) => (prev === BANKS[0] ? list[0].name : prev));
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) setBanksError(err instanceof Error ? err.message : 'Could not load banks');
      });
    return () => {
      cancelled = true;
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, real, editingBeneficiary?.id]);

  // Verify the account with the provider as soon as bank + 10 digits are present.
  useEffect(() => {
    if (!open || !real) return undefined;
    if (accountNumber.length !== 10 || !bankCode) {
      setLookup({ state: 'idle' });
      return undefined;
    }
    let cancelled = false;
    setLookup({ state: 'loading' });
    resolveBankAccount(accountNumber, bankCode)
      .then((resolved) => !cancelled && setLookup({ state: 'ok', name: resolved }))
      .catch((err: unknown) => {
        if (!cancelled) setLookup({ state: 'error', error: err instanceof Error ? err.message : 'Lookup failed' });
      });
    return () => {
      cancelled = true;
    };
  }, [open, real, accountNumber, bankCode]);

  const handleBankChange = (value: string) => {
    if (real) {
      const bank = banks.find((b) => b.code === value);
      setBankCode(value);
      if (bank) setBankName(bank.name);
    } else {
      setBankName(value);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (saving || !name.trim()) return;
    const wantsRule = createRuleAfter;
    setCreateRuleAfter(false);
    setError(null);
    const cleanedAcct = accountNumber.replace(/\D/g, '');
    const cleanCategory = category.trim() || 'Other';
    const bankChanged = Boolean(editingBeneficiary) && real && bankCode !== (editingBeneficiary?.bankCode ?? '');
    const paymentDetailsEntered = cleanedAcct.length > 0 || bankChanged;

    if (!editingBeneficiary || !real || paymentDetailsEntered) {
      if (cleanedAcct.length !== 10) {
        setError(
          editingBeneficiary && real
            ? 'Re-enter the full 10-digit account number to change the bank details.'
            : 'Nigerian NUBAN account number must be 10 digits.'
        );
        return;
      }
      if (real && lookup.state !== 'ok') {
        setError('Confirm the account name before saving.');
        return;
      }
    }

    setSaving(true);
    try {
      if (editingBeneficiary) {
        await updateBeneficiary(editingBeneficiary.id, {
          name: name.trim(),
          category: cleanCategory,
          ...(!real || paymentDetailsEntered ? { bankName, accountNumber: cleanedAcct } : {}),
          ...(real && paymentDetailsEntered ? { bankCode } : {}),
        });
      } else {
        const created = await createBeneficiary({
          name: name.trim(),
          bankName,
          ...(real ? { bankCode } : {}),
          accountNumber: cleanedAcct,
          category: cleanCategory,
        });
        if (wantsRule) setRuleForBeneficiaryId(created.id);
      }
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save beneficiary');
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
    <ModalShell
      open={open}
      onClose={onClose}
      title={editingBeneficiary ? 'Edit Beneficiary' : 'Add Beneficiary'}
      subtitle="Add an external Nigerian bank recipient for automated payouts"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label htmlFor="f-addbeneficiarymodal-recipient-entity-name-1" className="mb-1.5 block text-xs font-medium text-slate-700">Recipient / Entity Name *</label>
          <input id="f-addbeneficiarymodal-recipient-entity-name-1"
            type="text"
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. Mrs. Funke Adebayo"
            className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
          />
        </div>

        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
          <div>
            <label htmlFor="f-addbeneficiarymodal-bank-name-2" className="mb-1.5 block text-xs font-medium text-slate-700">Bank Name *</label>
            <select id="f-addbeneficiarymodal-bank-name-2"
              value={real ? bankCode : bankName}
              onChange={(e) => handleBankChange(e.target.value)}
              className="w-full rounded-xl border border-[#E4E4E4] bg-white px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            >
              {real
                ? banks.map((b) => (
                    <option key={b.code} value={b.code}>
                      {b.name}
                    </option>
                  ))
                : BANKS.map((b) => (
                    <option key={b} value={b}>
                      {b}
                    </option>
                  ))}
              {real && editingBeneficiary && !banks.some((b) => b.code === bankCode) && (
                <option value={bankCode}>{editingBeneficiary.bankName}</option>
              )}
            </select>
            {banksError && <p className="mt-1 text-xs text-rose-600">{banksError}</p>}
          </div>

          <div>
            <label htmlFor="f-addbeneficiarymodal-account-number-10-digit-nuban-3" className="mb-1.5 block text-xs font-medium text-slate-700">Account Number (10-digit NUBAN) *</label>
            <input id="f-addbeneficiarymodal-account-number-10-digit-nuban-3"
              type="text"
              inputMode="numeric"
              required={!(real && editingBeneficiary)}
              maxLength={10}
              value={accountNumber}
              onChange={(e) => setAccountNumber(e.target.value.replace(/\D/g, ''))}
              placeholder={real && editingBeneficiary ? `Leave blank to keep ${editingBeneficiary.accountNumber}` : '0123456789'}
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            />
          </div>
        </div>

        {real && (
          <div aria-live="polite" className="min-h-[1.25rem] text-xs">
            {lookup.state === 'loading' && <p className="text-slate-500">Verifying account…</p>}
            {lookup.state === 'ok' && (
              <p className="rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-emerald-800">
                Account name: <span className="font-semibold">{lookup.name}</span> — confirm this is the right recipient.
              </p>
            )}
            {lookup.state === 'error' && <p className="text-rose-600">{lookup.error}</p>}
          </div>
        )}

        <CategoryCombobox
          label="Category *"
          value={category}
          onChange={setCategory}
          suggestions={categorySuggestions}
          placeholder="e.g. Family Support, Tuition..."
          required
          menuPlacement="top"
        />

        {error && (
          <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            {error}
          </div>
        )}

        <div className="flex items-center gap-3 pt-1">
          <button
            type="button"
            onClick={onClose}
            className="flex-1 rounded-xl border border-[#E4E4E4] bg-white py-2.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={saving}
            className="flex-1 rounded-xl bg-[#24A0ED] py-2.5 text-sm font-semibold text-white hover:bg-[#1B8CD4] disabled:opacity-60"
          >
            {saving ? 'Saving…' : editingBeneficiary ? 'Save Changes' : 'Save Beneficiary'}
          </button>
        </div>
        {!editingBeneficiary && (
          <button
            type="submit"
            disabled={saving}
            onClick={() => setCreateRuleAfter(true)}
            className="w-full rounded-xl border border-[#24A0ED] bg-white py-2.5 text-sm font-semibold text-[#24A0ED] hover:bg-[#F4F9FF] disabled:opacity-60"
          >
            Save Beneficiary and Create Split Rule
          </button>
        )}
      </form>
    </ModalShell>
    <SplitRuleModal open={ruleForBeneficiaryId !== null} onClose={() => setRuleForBeneficiaryId(null)} presetBeneficiaryId={ruleForBeneficiaryId ?? undefined} />
    </>
  );
};

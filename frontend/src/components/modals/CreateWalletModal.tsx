import React, { useEffect, useMemo, useState } from 'react';
import { useAppState } from '../../context/AppStateContext';
import { koboToNairaString, nairaToKobo } from '../../lib/money';
import { Wallet, WalletColor } from '../../types/paysplit';
import { CategoryCombobox } from '../CategoryCombobox';
import { ModalShell } from './ModalShell';
import { SplitRuleModal } from './SplitRuleModal';

interface CreateWalletModalProps {
  open: boolean;
  onClose: () => void;
  editingWallet?: Wallet | null;
}

const DEFAULT_WALLET_CATEGORIES = ['Emergency', 'Vacation', 'Investment', 'Rent & Housing', 'Education', 'Savings'];
const COLORS: { value: WalletColor; label: string; dotClass: string }[] = [
  { value: 'green', label: 'Green', dotClass: 'bg-emerald-500' },
  { value: 'red', label: 'Coral Red', dotClass: 'bg-rose-500' },
  { value: 'purple', label: 'Purple', dotClass: 'bg-violet-500' },
  { value: 'blue', label: 'Sky Blue', dotClass: 'bg-[#24A0ED]' },
  { value: 'amber', label: 'Amber', dotClass: 'bg-amber-500' },
];

export const CreateWalletModal: React.FC<CreateWalletModalProps> = ({ open, onClose, editingWallet }) => {
  const { state, createWallet, updateWallet } = useAppState();
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [name, setName] = useState('');
  const [category, setCategory] = useState('Emergency');
  const [targetInput, setTargetInput] = useState('');
  const [noTarget, setNoTarget] = useState(false);
  const [color, setColor] = useState<WalletColor>('green');
  const [description, setDescription] = useState('');
  // "Save and create split rule": after saving, open the rule form with this wallet already chosen.
  const [ruleForWalletId, setRuleForWalletId] = useState<string | null>(null);

  const categorySuggestions = useMemo(
    () => [...DEFAULT_WALLET_CATEGORIES, ...state.wallets.map((w) => w.category)],
    [state.wallets]
  );

  useEffect(() => {
    if (editingWallet) {
      setName(editingWallet.name);
      setCategory(editingWallet.category);
      setNoTarget(editingWallet.targetKobo === null);
      setTargetInput(editingWallet.targetKobo ? koboToNairaString(editingWallet.targetKobo).replace(/,/g, '') : '');
      setColor(editingWallet.color);
      setDescription(editingWallet.description ?? '');
    } else {
      setName('');
      setCategory('Emergency');
      setTargetInput('');
      setNoTarget(false);
      setColor('green');
      setDescription('');
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editingWallet?.id, open]);

  const [createRuleAfter, setCreateRuleAfter] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || saving) return;
    const wantsRule = createRuleAfter;
    setCreateRuleAfter(false);
    setSaveError(null);
    const cleanCategory = category.trim() || 'Savings';
    if (!noTarget && targetInput.trim() && nairaToKobo(targetInput) <= 0) {
      setSaveError('Enter the target as a positive amount in naira, or tick "No Targeted Amount".');
      return;
    }
    const targetKobo = noTarget ? null : Math.max(0, nairaToKobo(targetInput)) || null;
    setSaving(true);
    try {
      if (editingWallet) {
        await updateWallet(editingWallet.id, { name, category: cleanCategory, targetKobo, color, description });
      } else {
        const created = await createWallet({ name, category: cleanCategory, targetKobo, color, description });
        if (wantsRule) setRuleForWalletId(created.id);
      }
      onClose();
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Could not save wallet');
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
    <ModalShell
      open={open}
      onClose={onClose}
      title={editingWallet ? 'Edit Wallet' : 'Create New Wallet'}
      subtitle="Organize automated salary allocations into dedicated savings buckets"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {saveError && (
          <p role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            {saveError}
          </p>
        )}
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
          <div>
            <label htmlFor="f-createwalletmodal-wallet-name-1" className="mb-1.5 block text-xs font-medium text-slate-700">Wallet Name *</label>
            <input id="f-createwalletmodal-wallet-name-1"
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Children school fees"
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
            />
          </div>

          <CategoryCombobox
            label="Category *"
            value={category}
            onChange={setCategory}
            suggestions={categorySuggestions}
            placeholder="e.g. Emergency, Car Fund..."
            required
          />

          <div>
            <label htmlFor="f-createwalletmodal-budget-target-amount-2" className="mb-1.5 block text-xs font-medium text-slate-700">Budget Target Amount (₦)</label>
            <input id="f-createwalletmodal-budget-target-amount-2"
              type="text"
              disabled={noTarget}
              value={noTarget ? '' : targetInput}
              onChange={(e) => setTargetInput(e.target.value)}
              placeholder="e.g. 1500000"
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 disabled:bg-slate-100 disabled:text-slate-400 focus:border-[#24A0ED] focus:outline-none"
            />
            <label className="mt-2 flex items-center gap-2 text-xs text-slate-600 cursor-pointer">
              <input
                type="checkbox"
                checked={noTarget}
                onChange={(e) => setNoTarget(e.target.checked)}
                className="rounded border-slate-300 text-[#24A0ED]"
              />
              No Targeted Amount
            </label>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">Accent Color</label>
            <div className="grid grid-cols-5 gap-2 pt-1">
              {COLORS.map((c) => (
                <button
                  key={c.value}
                  type="button"
                  title={c.label}
                  onClick={() => setColor(c.value)}
                  className={`flex h-10 items-center justify-center rounded-xl border transition ${
                    color === c.value
                      ? 'border-[#24A0ED] bg-[#F4F9FF] ring-2 ring-[#24A0ED]/20'
                      : 'border-[#E4E4E4] bg-white hover:bg-slate-50'
                  }`}
                >
                  <span className={`h-4 w-4 rounded-full ${c.dotClass}`} />
                </button>
              ))}
            </div>
          </div>
        </div>

        <div>
          <label htmlFor="f-createwalletmodal-description" className="mb-1.5 block text-xs font-medium text-slate-700">Description (optional)</label>
          <textarea
            id="f-createwalletmodal-description"
            value={description}
            maxLength={300}
            rows={2}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="What is this wallet for?"
            className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
          />
        </div>

        <div className="flex flex-wrap items-center gap-3 pt-2">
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
            {saving ? 'Saving…' : editingWallet ? 'Save Wallet' : 'Save Wallet'}
          </button>
          {!editingWallet && (
            <button
              type="submit"
              disabled={saving}
              onClick={() => setCreateRuleAfter(true)}
              className="w-full rounded-xl border border-[#24A0ED] bg-white py-2.5 text-sm font-semibold text-[#24A0ED] hover:bg-[#F4F9FF] disabled:opacity-60"
            >
              Save Wallet and Create Split Rule
            </button>
          )}
        </div>
      </form>
    </ModalShell>
    <SplitRuleModal open={ruleForWalletId !== null} onClose={() => setRuleForWalletId(null)} presetWalletId={ruleForWalletId ?? undefined} />
    </>
  );
};

import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, Plus } from 'lucide-react';

interface CategoryComboboxProps {
  value: string;
  onChange: (nextValue: string) => void;
  suggestions: string[];
  label?: string;
  placeholder?: string;
  required?: boolean;
  menuPlacement?: 'bottom' | 'top';
}

/**
 * Free-text category input paired with a filterable suggestion dropdown.
 * Users can type any custom category name or pick from starter/existing categories.
 */
export const CategoryCombobox: React.FC<CategoryComboboxProps> = ({
  value,
  onChange,
  suggestions,
  label = 'Category',
  placeholder = 'Type or select a category',
  required = false,
  menuPlacement = 'bottom',
}) => {
  const [open, setOpen] = useState(false);
  const [showAllOnOpen, setShowAllOnOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
        setShowAllOnOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    return () => document.removeEventListener('mousedown', handleOutside);
  }, []);

  const uniqueSuggestions = useMemo(() => {
    const seen = new Set<string>();
    const list: string[] = [];
    for (const raw of suggestions) {
      const cleaned = raw.trim();
      if (!cleaned) continue;
      const key = cleaned.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      list.push(cleaned);
    }
    return list;
  }, [suggestions]);

  const trimmed = value.trim();
  const filtered = useMemo(() => {
    if (showAllOnOpen || !trimmed) return uniqueSuggestions;
    const q = trimmed.toLowerCase();
    return uniqueSuggestions.filter((item) => item.toLowerCase().includes(q));
  }, [uniqueSuggestions, trimmed, showAllOnOpen]);

  const exactMatch = uniqueSuggestions.some((s) => s.toLowerCase() === trimmed.toLowerCase());

  const handleSelect = (selected: string) => {
    onChange(selected);
    setOpen(false);
    setShowAllOnOpen(false);
  };

  return (
    <div ref={containerRef} className="relative">
      {label && <label className="mb-1.5 block text-xs font-medium text-slate-700">{label}</label>}
      <div className="relative">
        <input
          type="text"
          required={required}
          value={value}
          onFocus={() => {
            setOpen(true);
            setShowAllOnOpen(true);
          }}
          onChange={(e) => {
            onChange(e.target.value);
            setOpen(true);
            setShowAllOnOpen(false);
          }}
          placeholder={placeholder}
          className="w-full rounded-xl border border-[#E4E4E4] bg-white py-2.5 pl-3 pr-9 text-sm text-slate-900 focus:border-[#24A0ED] focus:outline-none"
        />
        <button
          type="button"
          tabIndex={-1}
          aria-label="Toggle category suggestions"
          onClick={() => {
            setOpen((prev) => {
              const next = !prev;
              if (next) setShowAllOnOpen(true);
              return next;
            });
          }}
          className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-1 text-slate-400 hover:text-slate-700"
        >
          <ChevronDown className={`h-4 w-4 transition-transform ${open ? 'rotate-180' : ''}`} />
        </button>
      </div>

      {open && (
        <div
          className={`absolute left-0 right-0 z-50 max-h-44 overflow-y-auto rounded-2xl border border-[#E4E4E4] bg-white p-1.5 shadow-modal ${
            menuPlacement === 'top' ? 'bottom-full mb-1.5' : 'mt-1.5'
          }`}
        >
          {filtered.map((item) => {
            const isSelected = item.toLowerCase() === trimmed.toLowerCase();
            return (
              <button
                key={item}
                type="button"
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => handleSelect(item)}
                className={`flex w-full items-center justify-between rounded-xl px-3 py-2 text-left text-xs transition ${
                  isSelected
                    ? 'bg-[#F4F9FF] font-semibold text-[#24A0ED]'
                    : 'text-slate-700 hover:bg-slate-50'
                }`}
              >
                <span>{item}</span>
                {isSelected && <Check className="h-3.5 w-3.5" />}
              </button>
            );
          })}

          {trimmed && !exactMatch && (
            <button
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => handleSelect(trimmed)}
              className="mt-0.5 flex w-full items-center gap-1.5 rounded-xl border-t border-slate-100 px-3 py-2 text-left text-xs font-semibold text-[#24A0ED] hover:bg-[#F4F9FF]"
            >
              <Plus className="h-3.5 w-3.5" />
              Use &ldquo;{trimmed}&rdquo;
            </button>
          )}
        </div>
      )}
    </div>
  );
};

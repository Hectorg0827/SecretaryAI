import { useEffect, useId, useRef, useState } from 'react';
import { ChevronDown, X } from 'lucide-react';
import { tl, useT } from '../../lib/i18n';
import { readList, productsIncomplete, search, withoutCode, type Choice, type CustomerChoice, type ListName } from '../../lib/pick';

const SHOWN = 50;

interface Props<T extends Choice> {
  label: string;
  value: string;
  /** null when the choice is cleared. */
  onPick: (choice: T | null) => void;
  /** The choices, or how to read them the first time the box is opened. */
  choices: T[] | (() => Promise<T[]>);
  /** Shown for a value that is already set but not in the list (yet). */
  valueName?: string;
  placeholder?: string;
  required?: boolean;
  disabled?: boolean;
  /** Lets a person keep what they typed, for codes that may not be in the list. */
  allowTyped?: boolean;
  /** Empty the box after each pick, for choosing several. */
  clearOnPick?: boolean;
  /** A line under the list, read when it is open. */
  note?: () => string;
  /** Inside a table that scrolls sideways, which would otherwise cut the list off. */
  inTable?: boolean;
  id?: string;
  className?: string;
}

/** A box you type in that only accepts something from its list. */
export function Picker<T extends Choice>({ label, value, onPick, choices, valueName, placeholder, required, disabled, allowTyped, clearOnPick, note, inTable, id, className = '' }: Props<T>) {
  useT();
  const base = useId();
  const input = useRef<HTMLInputElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState<string | null>(null); // null: showing the chosen name
  const [active, setActive] = useState(0);
  const [read, setRead] = useState<T[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [picked, setPicked] = useState<{ id: string; name: string } | null>(null);
  const list = Array.isArray(choices) ? choices : read;

  const load = () => {
    if (Array.isArray(choices) || read) return;
    setFailed(false);
    choices().then(setRead).catch(() => setFailed(true));
  };
  const name = value ? (picked?.id === value ? picked.name : list?.find((c) => c.id === value)?.name) ?? valueName ?? value : '';
  const found = list ? search(list, typed ?? '') : [];
  const shown = found.slice(0, SHOWN);
  const text = typed?.trim() ?? '';
  const own = Boolean(allowTyped && text && !list?.some((c) => c.id.toLowerCase() === text.toLowerCase()));
  const count = shown.length + (own ? 1 : 0);

  // The browser then refuses the form and points at this box, in its own words.
  useEffect(() => {
    input.current?.setCustomValidity(typed?.trim() || (required && !value) ? tl('Choose one from the list', 'Elija uno de la lista') : '');
  }, [typed, required, value]);
  useEffect(() => { if (open) box.current?.querySelector('[aria-selected="true"]')?.scrollIntoView?.({ block: 'nearest' }); }, [active, open]);

  const [spot, setSpot] = useState<{ top?: number; bottom?: number; left: number; width: number; maxHeight: number }>();
  useEffect(() => {
    if (!open || !inTable) return undefined;
    const follow = () => {
      const r = input.current?.getBoundingClientRect();
      if (!r) return;
      const below = window.innerHeight - r.bottom - 12, up = below < 220 && r.top > below;
      setSpot({ ...(up ? { bottom: window.innerHeight - r.top + 4 } : { top: r.bottom + 4 }), maxHeight: Math.min(288, up ? r.top - 12 : below),
        left: Math.max(8, Math.min(r.left, window.innerWidth - 264)), width: Math.max(r.width, 256) });
    };
    follow();
    window.addEventListener('scroll', follow, true); window.addEventListener('resize', follow);
    return () => { window.removeEventListener('scroll', follow, true); window.removeEventListener('resize', follow); };
  }, [open, inTable]);

  const close = () => { setOpen(false); setActive(0); };
  const choose = (choice: T) => {
    setPicked({ id: choice.id, name: choice.name });
    setTyped(null); close(); onPick(choice);
    if (clearOnPick) setPicked(null);
  };
  const at = (i: number) => (i < shown.length ? choose(shown[i]) : own ? choose({ id: text, name: text } as T) : undefined);
  const clear = () => { setTyped(null); setPicked(null); onPick(null); input.current?.focus(); };

  return <div ref={box} className={`relative min-w-0 ${className || 'w-64 max-w-full'}`}
    onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) { close(); if (own && shown.length === 0) at(shown.length); } }}>
    <input ref={input} id={id} type="text" role="combobox" autoComplete="off" spellCheck={false} disabled={disabled}
      aria-label={label} aria-expanded={open} aria-controls={`${base}-list`} aria-autocomplete="list" aria-required={required}
      aria-activedescendant={open && count ? `${base}-${active}` : undefined}
      placeholder={placeholder ?? label} value={typed ?? name}
      onFocus={(e) => { load(); e.target.select(); }}
      onClick={() => { load(); setOpen(true); }}
      onChange={(e) => {
        load(); setOpen(true); setActive(0);
        // What is being typed is not a choice yet, so the earlier one no longer counts.
        setTyped(e.target.value || null); setPicked(null); if (value) onPick(null);
      }}
      onKeyDown={(e) => {
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
          e.preventDefault(); load();
          if (!open) setOpen(true); else if (count) setActive((active + (e.key === 'ArrowDown' ? 1 : count - 1)) % count);
        } else if (e.key === 'Enter' && open && typed !== null) { e.preventDefault(); if (count) at(active); }
        else if (e.key === 'Enter' && open && count) { e.preventDefault(); at(active); }
        else if (e.key === 'Escape' && open) { e.stopPropagation(); setTyped(null); close(); }
      }}
      className="min-h-9 w-full rounded-lg border border-slate-300 bg-white py-1 pl-2.5 pr-8 text-sm text-slate-900 placeholder:text-slate-500 focus-visible:outline-2 focus-visible:outline-blue-600 disabled:opacity-60" />
    {value && !required && !disabled
      ? <button type="button" aria-label={tl(`Clear ${label}`, `Quitar ${label}`)} onClick={clear} className="absolute right-0 top-0 flex h-9 w-8 items-center justify-center text-slate-500 hover:text-slate-900"><X size={15} aria-hidden="true" /></button>
      : <ChevronDown size={16} aria-hidden="true" className="pointer-events-none absolute right-2 top-2.5 text-slate-500" />}
    {/* A label around this box must not turn a click on the list into a click on the input. */}
    {open && <div onClick={(e) => e.preventDefault()} style={inTable ? spot : undefined}
      className={`${inTable ? 'fixed' : 'absolute left-0 top-full mt-1 w-full'} z-50 max-h-72 min-w-64 max-w-[calc(100vw-2rem)] overflow-y-auto rounded-lg border border-slate-300 bg-white py-1 text-sm text-slate-900 shadow-lg`}>
      {failed ? <p role="alert" className="px-3 py-2 text-red-800">{tl('The list could not be read.', 'No se pudo leer la lista.')}{' '}
          <button type="button" className="font-semibold underline" onClick={load}>{tl('Try again', 'Intentar de nuevo')}</button></p>
        : !list && <p role="status" className="px-3 py-2 text-slate-600">{tl('Reading the list…', 'Leyendo la lista…')}</p>}
      {list && count === 0 && <p role="status" className="px-3 py-2 text-slate-600">{text ? tl(`Nothing matches “${text}”.`, `Nada coincide con “${text}”.`) : tl('The list is empty.', 'La lista está vacía.')}</p>}
      <ul id={`${base}-list`} role="listbox" aria-label={label}>
        {[...shown, ...(own ? [{ id: text, name: tl(`Use “${text}” as typed`, `Usar “${text}” tal cual`) } as T] : [])].map((c, i) =>
          <li key={`${i}-${c.id}`} id={`${base}-${i}`} role="option" aria-selected={i === active}
            onPointerDown={(e) => e.preventDefault()} onClick={() => at(i)} onPointerMove={() => { if (i !== active) setActive(i); }}
            className={`flex min-h-11 cursor-pointer flex-col justify-center px-3 py-1.5 ${i === active ? 'bg-blue-50' : ''}`}>
            <span className="break-words font-medium">{c.name}</span>
            {c.detail && <span className="text-xs text-slate-600">{c.detail}</span>}
          </li>)}
      </ul>
      {found.length > SHOWN && <p className="px-3 py-2 text-xs text-slate-600">{tl(`Showing ${SHOWN} of ${found.length}. Keep typing to narrow it.`, `Se muestran ${SHOWN} de ${found.length}. Siga escribiendo.`)}</p>}
      {list && note?.() && <p className="border-t border-slate-200 px-3 py-2 text-xs text-slate-600">{note()}</p>}
    </div>}
  </div>;
}

type Ready<T extends Choice> = Omit<Props<T>, 'choices' | 'label'> & { label?: string };
const from = (name: ListName) => () => readList(name);
const readCustomers = from('customers'), readProducts = from('products'), readSuppliers = from('suppliers'), readOrderProducts = from('order-products');

export function CustomerPicker(p: Ready<CustomerChoice>) {
  return <Picker choices={readCustomers} placeholder={tl('Find a customer', 'Buscar cliente')} {...p} label={p.label ?? tl('Customer', 'Cliente')} />;
}
const noCode = () => { const n = withoutCode(); return productsIncomplete() ? tl('QuickBooks did not answer, so some products are missing.', 'QuickBooks no respondió, así que faltan productos.') : n ? tl(`Products without a code in QuickBooks, not shown: ${n}`, `Productos sin código en QuickBooks, no incluidos: ${n}`) : ''; };
/** Sends the product code. A code that is not in the list can still be used as typed. */
export function ProductPicker(p: Ready<CustomerChoice>) {
  return <Picker choices={readProducts} note={noCode} allowTyped placeholder={tl('Find a product', 'Buscar producto')} {...p} label={p.label ?? tl('Product', 'Producto')} />;
}
/** Products for an order: sends the QuickBooks id, and ``detail`` is the item number. Nothing can be typed in. */
export function OrderProductPicker(p: Ready<CustomerChoice>) {
  return <Picker choices={readOrderProducts} placeholder={tl('Find a product by name or item number', 'Buscar producto por nombre o código')} {...p} label={p.label ?? tl('Product', 'Producto')} />;
}
export function SupplierPicker(p: Ready<CustomerChoice>) {
  return <Picker choices={readSuppliers} allowTyped placeholder={tl('Find a supplier', 'Buscar proveedor')} {...p} label={p.label ?? tl('Supplier', 'Proveedor')} />;
}

const STATES = 'AL Alabama,AK Alaska,AZ Arizona,AR Arkansas,CA California,CO Colorado,CT Connecticut,DE Delaware,DC District of Columbia,FL Florida,GA Georgia,HI Hawaii,ID Idaho,IL Illinois,IN Indiana,IA Iowa,KS Kansas,KY Kentucky,LA Louisiana,ME Maine,MD Maryland,MA Massachusetts,MI Michigan,MN Minnesota,MS Mississippi,MO Missouri,MT Montana,NE Nebraska,NV Nevada,NH New Hampshire,NJ New Jersey,NM New Mexico,NY New York,NC North Carolina,ND North Dakota,OH Ohio,OK Oklahoma,OR Oregon,PA Pennsylvania,PR Puerto Rico,RI Rhode Island,SC South Carolina,SD South Dakota,TN Tennessee,TX Texas,UT Utah,VT Vermont,VA Virginia,WA Washington,WV West Virginia,WI Wisconsin,WY Wyoming'
  .split(',').map((s) => ({ id: s.slice(0, 2), name: s.slice(3), detail: s.slice(0, 2) }));
export function StatePicker(p: Ready<Choice>) {
  return <Picker choices={STATES} placeholder={tl('State', 'Estado')} className="w-44 max-w-full" {...p} label={p.label ?? tl('State', 'Estado')} />;
}
/** QuickBooks holds "NY" for some customers and "New York" for others. */
export const stateCode = (text: string) => STATES.find((s) => [s.id, s.name].some((n) => n.toLowerCase() === text.trim().toLowerCase()))?.id ?? '';

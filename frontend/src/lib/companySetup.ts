/** Company Setup: records other features need, plus the settings that had no screen. */
import { api } from './api';

const base = '/api/company-setup';
export interface Warehouse { id: string; code: string; name: string }
export type StockUnit = 'case' | 'unit' | 'pallet';
export interface StockProduct { sku: string; product_name: string; base_unit: StockUnit; qb_item_id: string | null }
export type Channel = 'on_premise' | 'off_premise' | 'chain' | 'distributor' | 'direct' | 'other';
export const CHANNELS: Record<Channel, string> = { on_premise: 'Bar or restaurant', off_premise: 'Store', chain: 'Chain', distributor: 'Distributor', direct: 'Direct to consumer', other: 'Other' };
export interface Customer { id: string; name: string; state: string | null }
export interface License { id?: string; state_code: string; license_number: string; license_type: string; expiration_date: string | null; status: string }
export interface StateRates {
  state_code: string; importer_margin_pct: string | null; state_excise_per_case: string | null; wholesaler_markup_pct: string | null;
  retailer_markup_pct: string | null; sales_tax_pct: string | null; source_note: string;
}
export interface CaseSize { sku: string; bottles_per_case: number | null; bottle_size_ml: number | null; annual_volume_cases: string | null }
export interface SpecialPrice {
  id: string; customer_ref: string; customer_name: string; sku: string; special_price_per_case: string; starts_on: string; ends_on: string | null; reason: string; status: 'active' | 'ended';
}
export type Driver = 'revenue' | 'cases' | 'orders' | 'equal' | 'manual';
export interface CostPool { key: string; label: string; amount: string; driver: Driver; manual_shares?: Record<string, string> }
export interface MoneySettings { currency: string | null; low_cash_threshold: string | null; allocation_model: { cost_pools: CostPool[] }; vendor_categories: Record<string, string>; settings_available: boolean }
export type SenderCategory = 'supplier_update' | 'order' | 'shipping_broker' | 'compliance' | 'customer_problem' | 'other';
export const SENDER_CATEGORIES: Record<SenderCategory, string> = { supplier_update: 'Supplier updates', order: 'Orders', shipping_broker: 'Shipping and broker', compliance: 'Compliance', customer_problem: 'Customer problems', other: 'Other' };
export interface SenderRule { id: string; match_type: 'domain' | 'address'; match_value: string; category: SenderCategory }

export const companySetup = {
  stock: () => api.get<{ warehouses: Warehouse[]; products: StockProduct[] }>(`${base}/stock`),
  addWarehouse: (code: string, name: string) => api.post<Warehouse>(`${base}/warehouses`, { code, name }),
  renameWarehouse: (id: string, name: string) => api.put(`${base}/warehouses/${id}`, { name }),
  fromQuickBooks: () => api.get<{ products: StockProduct[]; left_out: number; more: number }>(`${base}/products/quickbooks`),
  saveProducts: (products: StockProduct[]) => api.post<{ saved: number }>(`${base}/products`, { products }),
  channels: () => api.get<{ channels: Record<string, Channel> }>(`${base}/customer-channels`),
  setChannel: (customer_id: string, channel: Channel | null) => api.put('/api/insights/brand-strategy/channels', { customer_id, channel }),
  customers: () => api.get<{ customers: Customer[] }>(`${base}/customers`),
  licenses: (id: string) => api.get<{ licenses: License[] }>(`/api/sales-ops/orders/customer-licenses/${encodeURIComponent(id)}`),
  saveLicense: (account_ref: string, l: License) => api.post<License>('/api/sales-ops/orders/customer-licenses', {
    account_ref, state_code: l.state_code, license_number: l.license_number, license_type: l.license_type, expiration_date: l.expiration_date || null, status: l.status }),
  rates: () => api.get<{ states: StateRates[]; sku_profiles: CaseSize[] }>('/api/insights/landed-price-builder/state-inputs'),
  saveState: (s: StateRates) => api.put(`/api/insights/landed-price-builder/state-inputs/${s.state_code}`, {
    importer_margin_pct: s.importer_margin_pct, state_excise_per_case: s.state_excise_per_case, wholesaler_markup_pct: s.wholesaler_markup_pct,
    retailer_markup_pct: s.retailer_markup_pct, sales_tax_pct: s.sales_tax_pct, source_note: s.source_note }),
  // Only the fields the server accepts; a saved row also carries its date.
  saveCaseSize: (c: CaseSize) => api.put(`/api/insights/landed-price-builder/sku-profiles/${encodeURIComponent(c.sku)}`, {
    bottles_per_case: c.bottles_per_case, bottle_size_ml: c.bottle_size_ml, annual_volume_cases: c.annual_volume_cases }),
  specials: () => api.get<{ items: SpecialPrice[]; can_edit: boolean }>('/api/insights/pricing-integrity/special-prices'),
  addSpecial: (body: { customer_ref: string; customer_name: string; sku: string; special_price_per_case: string; starts_on: string; ends_on: string | null; reason: string }) => api.post('/api/insights/pricing-integrity/special-prices', body),
  endSpecial: (id: string) => api.post(`/api/insights/pricing-integrity/special-prices/${id}/end`, {}),
  money: () => api.get<MoneySettings>('/api/finance/planning/settings'),
  saveMoney: (body: Partial<Pick<MoneySettings, 'currency' | 'low_cash_threshold' | 'allocation_model'>>) => api.put<MoneySettings>('/api/finance/planning/settings', body),
  senderRules: () => api.get<{ rules: SenderRule[] }>('/api/communications/sender-rules'),
  addSenderRule: (match_type: 'domain' | 'address', match_value: string, category: SenderCategory) => api.post('/api/communications/sender-rules', { match_type, match_value, category }),
  deleteSenderRule: (id: string) => api.delete(`/api/communications/sender-rules/${id}`),
};

export const errorText = (error: unknown) => (error instanceof Error ? error.message : 'Something went wrong; nothing was changed.');
export const today = () => { const d = new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); };

/** Cells copied from Excel: code, name, and optionally case / unit / pallet. */
export function readProducts(text: string): { products: StockProduct[]; problems: string[] } {
  const products: StockProduct[] = []; const problems: string[] = []; const seen = new Set<string>();
  const units: Record<string, StockUnit> = { case: 'case', caja: 'case', cs: 'case', unit: 'unit', unidad: 'unit', bottle: 'unit', botella: 'unit', each: 'unit', pallet: 'pallet', paleta: 'pallet' };
  text.split(/\r?\n/).forEach((line, index) => {
    if (!line.trim()) return;
    const [sku = '', name = '', unit = ''] = (line.includes('\t') ? line.split('\t') : line.split(',')).map((c) => c.trim().replace(/^"|"$/g, ''));
    if (index === 0 && /^(sku|code|c[oó]digo|item)\b/i.test(sku)) return;
    const base_unit = unit ? units[unit.toLowerCase().replace(/s$/, '')] ?? units[unit.toLowerCase()] : 'case';
    if (!sku || !name || !base_unit) problems.push(`Line ${index + 1}: needs a code, a name, and case, unit or pallet`);
    else if (seen.has(sku.toLowerCase())) problems.push(`Line ${index + 1}: ${sku} is repeated`);
    else { seen.add(sku.toLowerCase()); products.push({ sku, product_name: name, base_unit, qb_item_id: null }); }
  });
  return { products, problems };
}

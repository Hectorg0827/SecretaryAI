/** Orders to our suppliers. Money and quantities travel as text so nothing is rounded. */
import { api } from './api';

const base = '/api/supplier-orders';
export interface OrderLine {
  n: number; asked: string; removed?: boolean; status: 'matched' | 'assumed' | 'unclear'; item_id: string; item_name: string; sku: string; qty: string; cost: string | null;
  last_cost: string | null; amount: string | null; issues: string[]; can_confirm: boolean; candidates: { item_id: string; name: string }[];
}
export interface OrderCheck {
  supplier: { status: 'matched' | 'assumed' | 'unclear'; id: string; name: string; note: string; currency: string; email: string; candidates: { id: string; name: string }[] };
  lines: OrderLine[]; problems: string[]; ready: boolean; total: string; wanted_by: string; note: string; ship_to?: string;
}
export interface SupplierOrder {
  id: string; number: string; version: string; typed_text: string; result: OrderCheck | null; status: 'review' | 'sending' | 'failed' | 'sent' | 'received' | 'cancelled'; supplier: string | null;
  sent_to: string | null; qb_po_number: string | null; qb_note: string; sent_on: string | null; expected_by: string | null; received_on: string | null; reminders: number; created_at: string; total: string | null;
}
export interface OrderSettings { send_on: boolean; proforma_days: number }
export interface SupplierOrdersData { orders: SupplierOrder[]; done: SupplierOrder[]; settings: OrderSettings; sending: { on: boolean; why: string }; today: string }
export interface OrderReview {
  supplier_id?: string; supplier_ok?: boolean; lines?: Record<string, { item_id?: string; qty?: string; cost?: string; ok?: boolean; remove?: boolean }>; add?: string; wanted_by?: string; note?: string; ship_to?: string;
}

export const supplierOrders = {
  list: () => api.get<SupplierOrdersData>(base),
  suppliers: () => api.get<{ suppliers: { id: string; name: string }[] }>(`${base}/suppliers`),
  saveSettings: (body: OrderSettings) => api.put(`${base}/settings`, body),
  write: (text: string, source_ref: string) => api.post<SupplierOrder>(base, { text, source_ref }),
  review: (id: string, body: OrderReview) => api.post<SupplierOrder>(`${base}/${id}/review`, body),
  approve: (id: string, version: string, send_to: string) =>
    api.post<{ sent: boolean; number: string; to: string }>(`${base}/${id}/approve`, { version, send_to }),
  followUp: (id: string) => api.post(`${base}/${id}/follow-up`, {}),
  received: (id: string) => api.post(`${base}/${id}/received`, {}),
  cancel: (id: string) => api.post<{ in_quickbooks: boolean; number: string }>(`${base}/${id}/cancel`, {}),
};
export const cash = (value: string | null | undefined, currency = 'USD') => {
  if (value == null) return '—';
  const text = Number(value).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return currency === 'USD' ? `$${text}` : `${currency} ${text}`;
};
export const errorText = (error: unknown) => (error instanceof Error ? error.message : 'Something went wrong; nothing was changed.');

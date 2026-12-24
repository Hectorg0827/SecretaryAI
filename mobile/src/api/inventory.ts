import { apiFetch } from './client';

export type StockStatus = 'out_of_stock' | 'critical' | 'low' | 'healthy' | 'unassessed';

const PAGE_SIZE = 200; // the server's maximum

export interface InventoryItem {
  item_id: string;
  product_name: string;
  sku: string | null;
  qb_qty: number;
  warehouse_qty: number;
  total_qty: number;
  stock_status: StockStatus;
  /** QuickBooks shows less than zero on hand: the count needs correcting. */
  count_needs_checking?: boolean;
  weeks_remaining: number | null;
  needs_po: boolean;
  weekly_sell_rate?: number | null;
}

/** Every product, page by page. A list that changes while loading is an error, not a short list. */
export async function getInventory(): Promise<{ items: InventoryItem[]; total: number }> {
  const items: InventoryItem[] = [];
  for (;;) {
    const page = await apiFetch<{ items: InventoryItem[]; total: number }>(
      `/api/inventory/?limit=${PAGE_SIZE}&offset=${items.length}`,
    );
    if (!Array.isArray(page.items)) throw new Error('The inventory answer was incomplete. Pull to retry.');
    items.push(...page.items);
    if (items.length >= page.total) return { items, total: page.total };
    if (page.items.length === 0) throw new Error('Inventory changed while loading. Pull to retry.');
  }
}

/** One entry of GET /api/inventory/alerts (backend inventory._build_alert_dict). */
export interface InventoryAlert {
  item_id: string;
  product_name: string;
  total_qty: number;
  weeks_remaining: number | null;
  stock_status: 'low' | 'critical' | 'out_of_stock';
  needs_po: boolean;
}

export async function getInventoryAlerts(): Promise<{
  alerts: InventoryAlert[];
  count: number;
}> {
  return apiFetch<{ alerts: InventoryAlert[]; count: number }>('/api/inventory/alerts');
}

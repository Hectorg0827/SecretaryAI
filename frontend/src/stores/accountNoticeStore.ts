import { create } from 'zustand';

/** Whole-company problems that every page shares and one person can fix. */
interface AccountNotices {
  subscriptionEnded: boolean;
  quickBooksExpired: boolean;
  report: (notice: 'subscriptionEnded' | 'quickBooksExpired') => void;
  clear: (notice: 'subscriptionEnded' | 'quickBooksExpired') => void;
}

export const useAccountNoticeStore = create<AccountNotices>((set) => ({
  subscriptionEnded: false,
  quickBooksExpired: false,
  report: (notice) => set({ [notice]: true }),
  clear: (notice) => set({ [notice]: false }),
}));

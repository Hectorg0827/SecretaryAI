import { tl } from '../../lib/i18n';

export const INPUT = 'mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-normal';
export const PRIMARY = 'rounded-lg bg-blue-600 px-3 py-2 text-sm font-medium text-white disabled:opacity-50';
export const SECONDARY = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 disabled:opacity-50';

export function errorText(err: unknown): string {
  return err instanceof Error && err.message ? err.message
    : tl('That did not work. Refresh and check before trying again.', 'No funcionó. Actualice la página y revise antes de intentar de nuevo.');
}

export const PLACES: Record<string, string> = { US: 'U.S. federal', 'US-NY': 'New York', 'US-NJ': 'New Jersey', 'US-FL': 'Florida' };

export function classLabels(): Record<string, string> {
  return {
    still_wine: tl('Still wine', 'Vino tranquilo'), sparkling_wine: tl('Sparkling wine', 'Vino espumoso'),
    carbonated_wine: tl('Carbonated wine', 'Vino gasificado'), cider: tl('Cider', 'Sidra'), beer: tl('Beer', 'Cerveza'),
    spirits: tl('Spirits', 'Licores'), non_alcoholic: tl('No alcohol', 'Sin alcohol'),
  };
}

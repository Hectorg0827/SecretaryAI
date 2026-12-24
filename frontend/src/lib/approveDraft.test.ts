import { afterEach, describe, expect, it, vi } from 'vitest';

const { approve } = vi.hoisted(() => ({ approve: vi.fn() }));
vi.mock('./api', () => ({ api: { actions: { approve } } }));
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }));
import { approveDraft } from './approveDraft';

const refuse = (code: string, detail: Record<string, unknown> = {}) => Object.assign(new Error(code), { code, detail });

describe('approving a draft from any screen', () => {
  afterEach(() => { vi.unstubAllGlobals(); approve.mockReset(); });

  it('asks for the address, the money consent and the new address, then sends all answers together', async () => {
    approve.mockRejectedValueOnce(refuse('recipient_missing', { fields: ['to', 'qty'] }))
      .mockRejectedValueOnce(refuse('financial_consent_required', { recipient: 'v@x.com' }))
      .mockRejectedValueOnce(refuse('recipient_confirmation_required', { recipient: 'v@x.com' }))
      .mockResolvedValueOnce({ draft_id: 'd', status: 'approved' });
    vi.stubGlobal('prompt', vi.fn().mockReturnValueOnce('24').mockReturnValueOnce('v@x.com'));
    vi.stubGlobal('confirm', vi.fn().mockReturnValue(true));
    expect(await approveDraft('d', { product_name: 'Gin' })).toMatchObject({ status: 'approved' });
    expect(approve).toHaveBeenLastCalledWith('d', {
      edited_content: { product_name: 'Gin', qty: 24, to: 'v@x.com' },
      financial_disclosure_approved: true, recipient_approved: true,
    });
  });

  it('approves nothing when the person says the new address is wrong', async () => {
    approve.mockRejectedValueOnce(refuse('recipient_confirmation_required', { recipient: 'typo@x.com' }));
    vi.stubGlobal('confirm', vi.fn().mockReturnValue(false));
    expect(await approveDraft('d', {})).toBeNull();
    expect(approve).toHaveBeenCalledTimes(1);
  });

  it('does not loop when the server keeps refusing', async () => {
    approve.mockRejectedValue(refuse('recipient_confirmation_required'));
    vi.stubGlobal('confirm', vi.fn().mockReturnValue(true));
    await expect(approveDraft('d', {})).rejects.toThrow();
    expect(approve).toHaveBeenCalledTimes(2);
  });
});

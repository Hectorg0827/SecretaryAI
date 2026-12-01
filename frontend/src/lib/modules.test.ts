import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('./api', () => ({ api: { get: mocks.get } }));

import { MODULES_OFF, loadServerModules, resetServerModulesCache } from './modules';

beforeEach(() => {
  vi.clearAllMocks();
  resetServerModulesCache();
});

describe('server module switches (plan step 1.6)', () => {
  it('reads the switches from the settings endpoint', async () => {
    mocks.get.mockResolvedValue({ logistics: true, compliance: false, computer_use: true });
    await expect(loadServerModules()).resolves.toEqual({
      logistics: true, compliance: false, computer_use: true,
    });
    expect(mocks.get).toHaveBeenCalledWith('/api/settings/modules');
  });

  it('treats anything but an explicit true as off', async () => {
    mocks.get.mockResolvedValue({ logistics: 'true', compliance: 1, computer_use: null });
    await expect(loadServerModules()).resolves.toEqual(MODULES_OFF);
  });

  it('fails closed on an error and asks again next time', async () => {
    mocks.get.mockRejectedValueOnce(new Error('network'));
    await expect(loadServerModules()).resolves.toEqual(MODULES_OFF);
    mocks.get.mockResolvedValueOnce({ logistics: true, compliance: true, computer_use: false });
    await expect(loadServerModules()).resolves.toEqual({
      logistics: true, compliance: true, computer_use: false,
    });
    expect(mocks.get).toHaveBeenCalledTimes(2);
  });

  it('asks the server only once per page load after a success', async () => {
    mocks.get.mockResolvedValue({ logistics: false, compliance: true, computer_use: false });
    await loadServerModules();
    await loadServerModules();
    expect(mocks.get).toHaveBeenCalledTimes(1);
  });
});

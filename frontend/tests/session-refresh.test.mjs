import assert from 'node:assert/strict';
import { test } from 'node:test';
import axios, { AxiosError, isCancel } from 'axios';
import { createServer } from 'vite';

const accessKey = 'paysplit_access_token';
const refreshKey = 'paysplit_refresh_token';

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

test('authentication session changes during refresh', async (t) => {
  const vite = await createServer({
    configFile: false,
    envFile: false,
    appType: 'custom',
    optimizeDeps: { noDiscovery: true },
    server: { middlewareMode: true, hmr: false },
  });
  const originalAdapter = axios.defaults.adapter;
  const storage = new Map();
  globalThis.localStorage = {
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
    removeItem: (key) => storage.delete(key),
  };
  globalThis.window = { location: { href: '/dashboard' } };

  try {
    const setup = async () => {
      storage.clear();
      const refreshStarted = deferred();
      const releaseRefresh = deferred();
      const logoutStarted = deferred();
      const releaseLogout = deferred();
      const protectedCalls = [];
      let refreshes = 0;
      axios.defaults.adapter = async (config) => {
        const reply = (data, status = 200) => ({ config, data, status, headers: {} });
        if (config.url === '/auth/refresh') {
          refreshes += 1;
          refreshStarted.resolve();
          await releaseRefresh.promise;
          return reply({ access_token: 'rotated-access', refresh_token: 'rotated-refresh' });
        }
        if (config.url === '/auth/logout') {
          logoutStarted.resolve(JSON.parse(config.data).refresh_token);
          await releaseLogout.promise;
          return reply({});
        }
        if (config.url === '/auth/login') {
          return reply({ access_token: 'new-access', refresh_token: 'new-refresh' });
        }
        protectedCalls.push([config.url, config.headers.Authorization]);
        if (config.headers.Authorization === 'Bearer stale-access') {
          throw new AxiosError('Expired', 'ERR_BAD_REQUEST', config, undefined, reply({}, 401));
        }
        return reply({ status: 'approved' });
      };
      const { default: client } = await vite.ssrLoadModule('/src/api/client.ts');
      client.setTokens('stale-access', 'old-refresh');
      return { client, refreshStarted, releaseRefresh, logoutStarted, releaseLogout, protectedCalls,
        refreshes: () => refreshes };
    };

    await t.test('logout clears storage and cancels queued 401s before the refresh returns', async () => {
      const h = await setup();
      const first = assert.rejects(h.client.getMe(), isCancel);
      await h.refreshStarted.promise;
      const queued = assert.rejects(h.client.get('/kyc'), isCancel);
      await new Promise(setImmediate);
      const logout = h.client.logout();
      assert.equal(await h.logoutStarted.promise, 'old-refresh');
      assert.equal(h.client.isAuthenticated(), false);
      assert.equal(storage.size, 0);
      await queued;
      h.releaseRefresh.resolve();
      await first;
      h.releaseLogout.resolve();
      await logout;
      assert.equal(h.refreshes(), 1);
      assert.equal(h.protectedCalls.length, 2);
      vite.moduleGraph.invalidateAll();
      const { default: reloaded } = await vite.ssrLoadModule('/src/api/client.ts');
      assert.equal(reloaded.isAuthenticated(), false);
    });

    await t.test('old refresh and logout completions preserve a new sign-in', async () => {
      vite.moduleGraph.invalidateAll();
      const h = await setup();
      const first = assert.rejects(h.client.getMe(), isCancel);
      await h.refreshStarted.promise;
      const logout = h.client.logout();
      await h.logoutStarted.promise;
      await h.client.login('new@example.com', 'password');
      h.releaseRefresh.resolve();
      h.releaseLogout.resolve();
      await Promise.all([first, logout]);
      assert.equal(storage.get(accessKey), 'new-access');
      assert.equal(storage.get(refreshKey), 'new-refresh');
      await h.client.get('/kyc');
      assert.deepEqual(h.protectedCalls.at(-1), ['/kyc', 'Bearer new-access']);
      assert.equal(window.location.href, '/dashboard');
    });

    await t.test('ordinary refresh shares one rotation across authenticated requests', async () => {
      vite.moduleGraph.invalidateAll();
      const h = await setup();
      const me = h.client.getMe();
      await h.refreshStarted.promise;
      const kyc = h.client.get('/kyc');
      await new Promise(setImmediate);
      h.releaseRefresh.resolve();
      await Promise.all([me, kyc]);
      assert.equal(h.refreshes(), 1);
      assert.equal(storage.get(refreshKey), 'rotated-refresh');
      assert.deepEqual(h.protectedCalls.slice(2).sort(), [
        ['/auth/me', 'Bearer rotated-access'],
        ['/kyc', 'Bearer rotated-access'],
      ]);
    });
  } finally {
    axios.defaults.adapter = originalAdapter;
    delete globalThis.localStorage;
    delete globalThis.window;
    await vite.close();
  }
});

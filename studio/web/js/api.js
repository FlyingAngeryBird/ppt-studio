// JSON transport, enterprise session state, CSRF headers, and availability hooks.

const SESSION_USER_KEY = 'ppt-studio-session-user-v1';
const USER_LOCAL_KEYS = ['lastJob', 'ppt-studio-tracked-v1', 'ppt-studio-live-failure-v1'];
const USER_SESSION_KEYS = ['pptStudioAgentConversation', 'pptStudioConversationQueues'];

let onStorageUnavailable = () => {};
const sessionListeners = new Set();
const accountResetListeners = new Set();
let currentSession = null;
let sessionRequest = null;
let sessionRequestSeq = 0;
let redirectingToLogin = false;

const DEFAULT_API_TIMEOUT_MS = 30000;

async function fetchWithTimeout(url, options = {}, timeoutMs = DEFAULT_API_TIMEOUT_MS){
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  let timedOut = false;
  let timer = 0;
  const externalSignal = options?.signal;
  const onExternalAbort = () => controller?.abort();
  if (externalSignal && controller) {
    if (externalSignal.aborted) controller.abort();
    else externalSignal.addEventListener('abort', onExternalAbort, { once: true });
  }
  if (controller && Number.isFinite(timeoutMs) && timeoutMs > 0) {
    timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);
  }
  try {
    return await fetch(url, controller ? { ...options, signal: controller.signal } : options);
  } catch (error) {
    if (timedOut) {
      const err = new Error('服务响应超时，请稍后重试。');
      err.code = 'TIMEOUT';
      throw err;
    }
    if (error?.name === 'AbortError') throw error;
    const err = new Error('暂时无法连接制作服务，请检查网络或服务状态。');
    err.code = 'NETWORK';
    throw err;
  } finally {
    if (timer) clearTimeout(timer);
    if (externalSignal && controller) externalSignal.removeEventListener('abort', onExternalAbort);
  }
}

function observeStorageUnavailable(listener){
  onStorageUnavailable = listener;
}

function observeSession(listener){
  sessionListeners.add(listener);
  if (currentSession) listener(currentSession);
}

function observeAccountReset(listener){
  accountResetListeners.add(listener);
}

function sessionIdentity(data){
  if (!data || !data.authMode || data.authMode === 'local' || !data.userid) return '';
  return `${data.authMode}:${data.userid}`;
}

function clearClientUserState({ clearSessionMarker = false, reason = 'logout' } = {}){
  for (const key of USER_LOCAL_KEYS) {
    try { localStorage.removeItem(key); } catch {}
  }
  if (clearSessionMarker) {
    try { localStorage.removeItem(SESSION_USER_KEY); } catch {}
  }
  for (const key of USER_SESSION_KEYS) {
    try { sessionStorage.removeItem(key); } catch {}
  }
  accountResetListeners.forEach(fn => {
    try { fn({ reason }); } catch {}
  });
}

function getSession(){
  return currentSession;
}

function getCsrfToken(){
  return currentSession?.csrfToken || '';
}

function csrfHeaders(extra = {}){
  const headers = { ...extra };
  const token = getCsrfToken();
  if (token) headers['X-CSRF-Token'] = token;
  return headers;
}

function redirectToLogin(loginUrl = '/login', { preserveNext = true } = {}){
  if (redirectingToLogin || location.pathname === '/login') return;
  redirectingToLogin = true;
  if (!preserveNext) {
    location.assign(loginUrl);
    return;
  }
  const next = location.pathname + location.search + location.hash;
  const target = loginUrl.includes('?') ? loginUrl : `${loginUrl}?next=${encodeURIComponent(next || '/')}`;
  location.assign(target);
}

function handleUnauthorized(response, data){
  if (response?.status !== 401) return false;
  redirectToLogin(data?.error?.loginUrl || '/login');
  return true;
}

function applySession(data){
  const prevCurrent = sessionIdentity(currentSession);
  const nextIdentity = sessionIdentity(data);
  let switched = false;
  if (nextIdentity) {
    let prevIdentity = '';
    try { prevIdentity = localStorage.getItem(SESSION_USER_KEY) || ''; } catch {}
    switched = Boolean((prevIdentity && prevIdentity !== nextIdentity)
      || (prevCurrent && prevCurrent !== nextIdentity));
    try { localStorage.setItem(SESSION_USER_KEY, nextIdentity); } catch {}
  }
  currentSession = data;
  if (switched) {
    clearClientUserState({ reason: 'switch' });
  }
  sessionListeners.forEach(fn => {
    try { fn(data); } catch {}
  });
  return data;
}

async function loadSession({ force = false } = {}){
  if (!force && currentSession) return currentSession;
  if (!force && sessionRequest) return sessionRequest;
  const seq = ++sessionRequestSeq;
  const req = fetchWithTimeout('/api/me', { cache: 'no-store' }, 15000)
    .then(async response => {
      const data = await response.json().catch(() => ({}));
      if (handleUnauthorized(response, data)) return null;
      if (!response.ok) throw new Error(data.error?.message || '无法获取当前登录状态。');
      if (seq === sessionRequestSeq) return applySession(data);
      return currentSession || data;
    })
    .finally(() => {
      if (sessionRequest === req) sessionRequest = null;
    });
  sessionRequest = req;
  return req;
}

async function logoutSession(){
  const response = await fetchWithTimeout('/auth/logout', {
    method: 'POST',
    headers: csrfHeaders(),
  }, 15000);
  if (response.ok || response.status === 204 || response.status === 401) {
    currentSession = null;
    clearClientUserState({ clearSessionMarker: true, reason: 'logout' });
    redirectToLogin('/login', { preserveNext: false });
    return;
  }
  const data = await response.json().catch(() => ({}));
  throw new Error(data.error?.message || '退出登录失败，请重试。');
}

async function api(url, method = 'GET', payload, { timeoutMs = DEFAULT_API_TIMEOUT_MS, _csrfRetried = false } = {}){
  const upper = String(method || 'GET').toUpperCase();
  const isWrite = upper !== 'GET' && upper !== 'HEAD' && upper !== 'OPTIONS';
  if (isWrite && !currentSession) {
    await loadSession().catch(() => null);
  }
  const headers = isWrite ? csrfHeaders() : {};
  if (payload !== undefined) headers['Content-Type'] = 'application/json';
  const r = await fetchWithTimeout(url, {
    method: upper,
    ...(Object.keys(headers).length ? { headers } : {}),
    ...(payload === undefined ? {} : { body: JSON.stringify(payload) }),
  }, timeoutMs);
  if (r.status === 204) return null;
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    if (handleUnauthorized(r, data)) throw new Error('登录状态已过期，正在前往登录…');
    if (isWrite && r.status === 403 && data?.error?.code === 'csrf_failed' && !_csrfRetried) {
      const refreshed = await loadSession({ force: true }).catch(() => null);
      if (refreshed?.csrfToken) {
        return api(url, method, payload, { timeoutMs, _csrfRetried: true });
      }
    }
    if (r.status === 503) onStorageUnavailable();
    const error = new Error(data.error?.message || '请求失败，请重试。');
    error.status = r.status;
    error.code = data.error?.code || '';
    throw error;
  }
  return data;
}

export {
  api,
  clearClientUserState,
  csrfHeaders,
  fetchWithTimeout,
  getCsrfToken,
  getSession,
  handleUnauthorized,
  loadSession,
  logoutSession,
  observeAccountReset,
  observeSession,
  observeStorageUnavailable,
};

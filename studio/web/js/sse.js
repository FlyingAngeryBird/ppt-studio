// Shared job event stream hub: reference-counted SSE per job with ping watchdog,
// exponential backoff reconnect, polling fallback, and visibility/online recovery.

import { handleUnauthorized, observeAccountReset } from './api.js';
import { TERMINAL_STATES } from './state.js';

const WATCHDOG_MS = 45000;
const INITIAL_BACKOFF_MS = 1000;
const MAX_BACKOFF_MS = 15000;
const POLL_FALLBACK_MS = 3000;

function openJobEvents(jobUrl){
  return new EventSource(jobUrl + '/events');
}

function readJobEvent(event){
  return JSON.parse(event.data);
}

const streams = new Map();
let globalHooksBound = false;

function bindGlobalHooks(){
  if (globalHooksBound || typeof document === 'undefined') return;
  globalHooksBound = true;
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return;
    for (const entry of streams.values()) {
      if (entry.terminal) continue;
      entry.check();
      if (!entry.es) entry.connect();
    }
  });
  window.addEventListener('online', () => {
    for (const entry of streams.values()) {
      if (entry.terminal) continue;
      entry.backoffMs = INITIAL_BACKOFF_MS;
      entry.check();
      if (!entry.es) entry.connect();
    }
  });
  observeAccountReset(() => resetAllJobStreams());
}

function destroyEntry(jobId, entry){
  entry.closed = true;
  if (entry.es) {
    try { entry.es.close(); } catch {}
    entry.es = null;
  }
  clearTimeout(entry.retryTimer);
  clearTimeout(entry.pollTimer);
  clearInterval(entry.watchdogTimer);
  entry.retryTimer = 0;
  entry.pollTimer = 0;
  entry.watchdogTimer = 0;
  if (streams.get(jobId) === entry) streams.delete(jobId);
}

function resetAllJobStreams(){
  for (const [jobId, entry] of [...streams.entries()]) {
    destroyEntry(jobId, entry);
  }
}

function createEntry(jobId){
  const url = '/api/jobs/' + encodeURIComponent(jobId);
  const entry = {
    jobId,
    url,
    subscribers: new Set(),
    es: null,
    lastJob: null,
    lastUpdated: 0,
    lastActivityAt: Date.now(),
    backoffMs: INITIAL_BACKOFF_MS,
    retryTimer: 0,
    pollTimer: 0,
    watchdogTimer: 0,
    inFlightCheck: null,
    terminal: false,
    closed: false,
    notify(job, meta = {}){
      if (entry.closed || !job || typeof job !== 'object') return;
      const updated = Number(job.updated) || 0;
      if (!meta.synthetic && updated && entry.lastUpdated && updated < entry.lastUpdated
          && !TERMINAL_STATES.has(job.state)) {
        return;
      }
      if (updated >= entry.lastUpdated) entry.lastUpdated = updated;
      entry.lastJob = job;
      entry.lastActivityAt = Date.now();
      const isTerminal = TERMINAL_STATES.has(job.state);
      if (isTerminal) {
        entry.terminal = true;
        if (entry.es) {
          try { entry.es.close(); } catch {}
          entry.es = null;
        }
        clearTimeout(entry.retryTimer);
        clearTimeout(entry.pollTimer);
        clearInterval(entry.watchdogTimer);
        entry.retryTimer = 0;
        entry.pollTimer = 0;
        entry.watchdogTimer = 0;
      }
      for (const sub of [...entry.subscribers]) {
        try { sub.onEvent(job, meta); } catch {}
      }
      if (isTerminal) {
        // Release completed hub entry once all current subscribers have received the terminal event.
        if (streams.get(jobId) === entry) streams.delete(jobId);
        entry.closed = true;
      }
    },
    check(){
      if (entry.closed || entry.terminal) return Promise.resolve(entry.lastJob);
      if (entry.inFlightCheck) return entry.inFlightCheck;
      entry.inFlightCheck = fetch(url, { cache: 'no-store' })
        .then(async response => {
          if (entry.closed || entry.terminal) return null;
          if (response.status === 401) {
            const data = await response.json().catch(() => ({}));
            destroyEntry(jobId, entry);
            handleUnauthorized(response, data);
            return null;
          }
          if (response.status === 403 || response.status === 404) {
            const synth = {
              id: jobId,
              state: 'failed',
              error: {
                code: response.status === 403 ? 'forbidden' : 'not_found',
                message: response.status === 403 ? '无权访问这条任务记录。' : '这条任务记录已不可用。',
              },
            };
            entry.notify(synth, { synthetic: true, status: response.status });
            return synth;
          }
          if (response.ok) {
            const job = await response.json().catch(() => null);
            if (job && !entry.closed) entry.notify(job);
            return job;
          }
          return null;
        })
        .catch(() => null)
        .finally(() => { entry.inFlightCheck = null; });
      return entry.inFlightCheck;
    },
    schedulePoll(){
      if (entry.closed || entry.terminal || entry.es || entry.pollTimer) return;
      entry.pollTimer = setTimeout(async () => {
        entry.pollTimer = 0;
        if (entry.closed || entry.terminal || entry.es) return;
        await entry.check();
        entry.schedulePoll();
      }, POLL_FALLBACK_MS);
    },
    scheduleReconnect(){
      if (entry.closed || entry.terminal || entry.retryTimer) return;
      const delay = entry.backoffMs;
      entry.backoffMs = Math.min(MAX_BACKOFF_MS, Math.round(entry.backoffMs * 1.8));
      entry.retryTimer = setTimeout(() => {
        entry.retryTimer = 0;
        if (!entry.closed && !entry.terminal) entry.connect();
      }, delay);
    },
    connect(){
      if (entry.closed || entry.terminal || entry.es || typeof EventSource !== 'function') {
        if (typeof EventSource !== 'function') entry.schedulePoll();
        return;
      }
      let es;
      try {
        es = openJobEvents(url);
      } catch {
        entry.schedulePoll();
        entry.scheduleReconnect();
        return;
      }
      entry.es = es;
      entry.lastActivityAt = Date.now();
      es.onopen = () => {
        if (entry.es !== es) return;
        entry.backoffMs = INITIAL_BACKOFF_MS;
        entry.lastActivityAt = Date.now();
        clearTimeout(entry.pollTimer);
        entry.pollTimer = 0;
      };
      es.addEventListener('ping', () => {
        if (entry.es !== es) return;
        entry.lastActivityAt = Date.now();
      });
      es.onmessage = event => {
        if (entry.es !== es || entry.closed) return;
        entry.backoffMs = INITIAL_BACKOFF_MS;
        entry.lastActivityAt = Date.now();
        let job;
        try { job = readJobEvent(event); } catch { return; }
        entry.notify(job);
      };
      es.onerror = () => {
        if (entry.es !== es) return;
        try { es.close(); } catch {}
        entry.es = null;
        if (entry.closed || entry.terminal) return;
        void entry.check();
        entry.schedulePoll();
        entry.scheduleReconnect();
      };
    },
  };

  entry.watchdogTimer = setInterval(() => {
    if (entry.closed || entry.terminal || document.hidden) return;
    if (entry.es && Date.now() - entry.lastActivityAt > WATCHDOG_MS) {
      try { entry.es.close(); } catch {}
      entry.es = null;
      void entry.check();
      entry.schedulePoll();
      entry.scheduleReconnect();
    }
  }, 15000);

  streams.set(jobId, entry);
  entry.connect();
  return entry;
}

function subscribeJob(jobId, onEvent){
  bindGlobalHooks();
  const id = String(jobId || '').trim();
  if (!id || typeof onEvent !== 'function') {
    return { unsubscribe(){}, check: () => Promise.resolve(null) };
  }
  const entry = streams.get(id) || createEntry(id);
  const sub = { onEvent };
  entry.subscribers.add(sub);
  if (entry.lastJob) {
    queueMicrotask(() => {
      if (entry.subscribers.has(sub) && entry.lastJob) {
        try { onEvent(entry.lastJob, { cached: true }); } catch {}
      }
    });
  }
  let active = true;
  return {
    check: () => entry.check(),
    unsubscribe(){
      if (!active) return;
      active = false;
      entry.subscribers.delete(sub);
      if (entry.subscribers.size === 0) destroyEntry(id, entry);
    },
  };
}

export {
  openJobEvents,
  readJobEvent,
  resetAllJobStreams,
  subscribeJob,
};

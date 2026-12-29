// Front-end entry point and view navigation.

import { loadAdmin, mountAdmin } from './admin.js';
import { getSession, logoutSession, observeAccountReset, observeSession, observeStorageUnavailable } from './api.js';
import { mountAttachments } from './attachments.js';
import { creation, mountConversation, openConversation, renderCreation, resetConversationState } from './conversation.js';
import { loadCatalogs, loadModes, mountCreate, refreshHealth, setMode } from './create.js';
import { mountEditor, openProjectWork } from './editor.js';
import { mountProduction, openProduction, productionJob } from './production.js';
import { S } from './state.js';
import { loadRecent, loadTasks, mountTasks, taskTimer, trackJob, tracked } from './tasks.js';
import { loadTemplates, mountTemplates } from './templates.js';
import { $, toast } from './utils.js';
import { closeLiveStream, loadWorks, mountWorks } from './works.js';

const crumb = $('#crumb');
let adminBootLoaded = false;

function canAccessAdmin(session = getSession()){
  return Boolean(session && session.authMode && session.authMode !== 'local' && session.isAdmin);
}

function syncSidebarActive(view){
  const activeConversation = view === 'conversation' ? (creation?.job?.conversation || creation?.conversationId || creation?.job?.id || null) : null;
  document.querySelectorAll('.nav-item').forEach(n => {
    const active = view !== 'conversation' && n.dataset.view === view;
    n.classList.toggle('active', active);
    if (active) n.setAttribute('aria-current', 'page');
    else n.removeAttribute('aria-current');
  });
  document.querySelectorAll('.recent-turn').forEach(btn => {
    const match = Boolean(activeConversation && btn.dataset.conversationId === activeConversation);
    btn.classList.toggle('active', match);
    if (match) btn.setAttribute('aria-current', 'page');
    else btn.removeAttribute('aria-current');
  });
}

function closeMobileNav(){
  const sidebar = $('#sidebar');
  const backdrop = $('#sidebar-backdrop');
  const toggle = $('#mobile-nav-toggle');
  sidebar?.classList.remove('is-open');
  if (backdrop) backdrop.hidden = true;
  toggle?.setAttribute('aria-expanded', 'false');
}

function renderSessionBar(session){
  const build = $('#studio-build');
  const version = session?.assetVersion;
  if (build) {
    const hash = typeof version === 'string' && /^(?:[a-f0-9]{7,12}|[a-f0-9]{40})$/i.test(version);
    build.textContent = hash ? ' · ' + version.slice(0, 8) : '';
    build.title = hash ? '资源版本 ' + version : '';
  }
  const bar = $('#user-bar');
  const badge = $('#user-badge');
  const quotaEl = $('#user-quota');
  const drain = $('#drain-banner');
  const navAdmin = $('#nav-admin');
  const adminAllowed = canAccessAdmin(session);
  if (navAdmin) navAdmin.hidden = !adminAllowed;
  if (drain) {
    drain.hidden = !session?.draining;
    if (session?.draining) {
      drain.textContent = session.drainReason || '系统正在准备升级维护，进行中的任务不受影响，暂缓新建任务。';
    }
  }
  if (!adminAllowed && (!$('#view-admin')?.hidden || location.hash === '#admin')) {
    adminBootLoaded = false;
    go('home', labels.home);
  } else if (adminAllowed && !$('#view-admin')?.hidden && !adminBootLoaded) {
    adminBootLoaded = true;
    loadAdmin();
  }
  if (!bar || !badge) return;
  const enterprise = Boolean(session && session.authMode && session.authMode !== 'local');
  bar.hidden = !enterprise;
  if (!enterprise) return;
  const roleTag = session.isAdmin ? ' · 管理员' : '';
  const deptTag = session.department ? `（${session.department}）` : '';
  badge.textContent = `${session.name || session.userid}${deptTag}${roleTag}`;
  badge.title = `${session.name || session.userid} (${session.userid})`;
  if (quotaEl) {
    const q = session.quota;
    if (q && q.dailyLimit > 0 && !session.isAdmin) {
      quotaEl.hidden = false;
      quotaEl.textContent = `今日剩余 ${q.dailyRemaining}/${q.dailyLimit}`;
    } else {
      quotaEl.hidden = true;
    }
  }
}

function go(view, label){
  closeMobileNav();
  if (view === 'conversation' && !creation) { view = 'home'; label = '创作台'; }
  if (view === 'production' && !productionJob?.id) { view = 'tasks'; label = labels.tasks; }
  const session = getSession();
  if (view === 'admin' && session && !canAccessAdmin(session)) { view = 'home'; label = labels.home; }
  for (const name of ['home','conversation','production','templates','works','tasks','admin']) {
    const section = $('#view-'+name);
    if (section) section.hidden = (name !== view);
  }
  syncSidebarActive(view);
  crumb.textContent = label;
  const hash = view === 'home' ? '' : view === 'production' ? '#production/' + productionJob.id : '#' + view;
  if (location.hash !== hash) history.replaceState(null, '', location.pathname + location.search + hash);
  const stage = $('.stage');
  if (stage) stage.scrollTop = 0;
  if (view === 'conversation') renderCreation(true);
  if (view === 'templates') loadTemplates();
  if (view === 'tasks') loadTasks();
  else clearTimeout(taskTimer);
  if (view === 'works') loadWorks();
  else closeLiveStream();
  if (view === 'admin') {
    if (canAccessAdmin(session)) {
      adminBootLoaded = true;
      loadAdmin();
    } else {
      adminBootLoaded = false;
    }
  }
}

/* 启动 */
const labels = { home:'创作台', conversation:'制作对话', templates:'模板广场', works:'我的作品', tasks:'我的任务', admin:'管理后台' };

function route(){
  const view = location.hash.slice(1);
  if (view.startsWith('production/')) {
    const jobId = view.split('/')[1] || '';
    if (openProduction(jobId) !== false) return;
    go('tasks', labels.tasks);
    return;
  }
  go(Object.hasOwn(labels,view) ? view : 'home', labels[view] || labels.home);
}

observeStorageUnavailable(refreshHealth);
observeSession(renderSessionBar);
observeAccountReset(() => { adminBootLoaded = false; });
$('#mobile-nav-toggle')?.addEventListener('click', () => {
  const sidebar = $('#sidebar');
  const backdrop = $('#sidebar-backdrop');
  const toggle = $('#mobile-nav-toggle');
  const open = !sidebar?.classList.contains('is-open');
  sidebar?.classList.toggle('is-open', open);
  if (backdrop) backdrop.hidden = !open;
  toggle?.setAttribute('aria-expanded', String(open));
});
$('#sidebar-backdrop')?.addEventListener('click', closeMobileNav);
$('#logout-button')?.addEventListener('click', async () => {
  try {
    await logoutSession();
  } catch (error) {
    toast(error.message || '退出登录失败，请重试。');
  }
});
mountCreate();
mountAttachments();
mountTemplates();
mountProduction();
mountConversation();
mountWorks();
mountEditor();
mountTasks();
mountAdmin();
window.openProjectWork = openProjectWork;
document.querySelectorAll('.nav-item').forEach(n => {
  n.onclick = () => go(n.dataset.view, labels[n.dataset.view]);
});
const helpDialog = $('#help-dialog');
function selectHelpTab(name){
  helpDialog.querySelectorAll('[data-help-tab]').forEach(tab => {
    const active = tab.dataset.helpTab === name;
    tab.classList.toggle('is-active', active);
    tab.setAttribute('aria-selected', String(active));
  });
  helpDialog.querySelectorAll('[data-help-panel]').forEach(panel => {
    panel.hidden = panel.dataset.helpPanel !== name;
  });
}
$('#help-button').onclick = () => {
  selectHelpTab('start');
  if (helpDialog && !helpDialog.open) helpDialog.showModal();
  refreshHealth();
};
$('#help-close').onclick = () => helpDialog.close();
$('#help-done').onclick = () => helpDialog.close();
helpDialog.onclick = event => {
  if (event.target === helpDialog) { helpDialog.close(); return; }
  const tab = event.target.closest?.('[data-help-tab]');
  if (tab) { selectHelpTab(tab.dataset.helpTab); return; }
  const goMode = event.target.closest?.('[data-help-mode]');
  if (goMode) {
    helpDialog.close();
    go('home', labels.home);
    setMode(goMode.dataset.helpMode);
    $('#prompt')?.focus();
  }
};
window.addEventListener('hashchange', route);
route();
refreshHealth();
loadCatalogs();
loadModes().catch(() => setMode(S.mode));
loadRecent();
for (const [id, state] of Object.entries(tracked)) {
  if (!state.terminal) trackJob(id);
}
if (creation?.job) {
  openConversation(creation.job.id, false).catch(error => {
    if (error?.status === 403 || error?.status === 404) resetConversationState();
  });
}

export {
  go,
  syncSidebarActive,
};

// Task center, recent conversations and completion notifications.

import { api, handleUnauthorized, observeAccountReset } from './api.js';
import { go, syncSidebarActive } from './app.js';
import { openConversation, productionError } from './conversation.js';
import { modeRules, profileLabels } from './create.js';
import { openProjectWork } from './editor.js';
import { openProduction, latestLiveActivity, updateProduction } from './production.js';
import { subscribeJob } from './sse.js';
import { TERMINAL_STATES } from './state.js';
import { findTemplate, invalidateTemplates, loadTemplates, openDrawer } from './templates.js';
import { $, htmlText, jobError, localJSON, retryLabel, reviewPendingText, timeText, toast } from './utils.js';
import { loadWorks, openWorkPreview, workDownloadUrl } from './works.js';

const taskIconPaths = {
  all:'M4 5h16v14H4zM8 10h8m-8 4h5',
  dialog:'M5 4h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-8l-5 4v-4H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM8 9h8m-8 4h5',
  doc:'M6 3h8l4 4v14H6zM14 3v5h4M9 12h6m-6 4h6',
  image:'M4 5h16v14H4zM4 16l5-5 4 4 2-2 5 5M16 9h.01',
  edit:'M12 5H5v14h14v-7m-9 3 1-4 7-7 3 3-7 7-4 1Z',
  extract:'M8 4h12v12M4 8h12v12H4zM8 12h4m-4 4h2',
  preview:'M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Zm12.5 0a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0Z',
  download:'M12 3v12m-4-4 4 4 4-4M5 16v4h14v-4',
  retry:'M4 12a8 8 0 1 1 3 6m-3-6V6m0 6h6',
  more:'M5 12h.01m6.99 0h.01m6.99 0h.01'
};

const taskModeIcons = {dialog:'dialog',doc:'doc',image:'image',edit:'edit',beautify:'edit',extract:'extract'};

const taskActionIcons = {preview:'preview',download:'download',retry:'retry',retry_in_conversation:'retry',open_conversation:'dialog',open_templates:'extract'};

const taskPrimaryActions = ['preview','download','open_templates','open_conversation'];

const taskLimit = 200;

let taskRequest = 0, taskTimer, taskData, taskError = false, taskListMarkup = '', inspectedTaskId = null;

let visibleTasks = [];

const taskBusy = new Set();

function taskIcon(name){
  return `<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="${taskIconPaths[name]}" stroke="currentColor" stroke-width="${name === 'more' ? 3 : 1.8}" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
}

async function fetchVisibleTasks(state){
  const path = `/api/tasks?limit=${taskLimit}&state=`;
  const data = await api(path + state);
  if (state !== 'all') return data;

  const counts = {...data.counts, all:data.counts.all - data.counts.failed - (data.counts.unavailable || 0)};
  let items = data.items.filter(job => job.state !== 'failed' && (job.state !== 'done' || job.deliveryStatus === 'verified'));
  if (items.length < Math.min(taskLimit, counts.all)) {
    // Backfill the list when hidden records took up slots in the server's first page.
    const states = ['active','done','cancelled'].filter(value => counts[value] > 0);
    const batches = await Promise.all(states.map(value => api(path + value)));
    const unique = new Map(batches.flatMap(batch => batch.items.map(job => [job.id, job])));
    items = [...unique.values()].sort((a,b) => b.created - a.created).slice(0, taskLimit);
  }
  return {items, counts};
}

async function loadTasks(){
  clearTimeout(taskTimer);
  if (document.hidden || $('#view-tasks').hidden) return;
  const request = ++taskRequest;
  let delay = 15000;
  taskError = false;
  renderTasks();
  try {
    const state = $('#task-filter').value;
    const data = await fetchVisibleTasks(state);
    if (request !== taskRequest || $('#view-tasks').hidden || document.hidden) return;
    delay = data.counts.active ? 3000 : 15000;
    taskData = data;
    renderTasks();
    void reconcileTaskFailure(data.items);
    if (inspectedTaskId && $('#job-dialog').open) {
      const inspected = data.items.find(job => job.id === inspectedTaskId);
      if (inspected) renderTaskDetails(inspected);
      else {
        const id = inspectedTaskId;
        const current = await api('/api/jobs/' + encodeURIComponent(id)).catch(() => null);
        if (current && inspectedTaskId === id && $('#job-dialog').open) renderTaskDetails(current);
      }
    }
  } catch {
    if (request === taskRequest && !$('#view-tasks').hidden) {
      taskError = true;
      renderTasks();
    }
  } finally {
    if (request === taskRequest && !document.hidden && !$('#view-tasks').hidden) taskTimer = setTimeout(loadTasks, delay);
  }
}

function syncTaskTabs(){
  const selection = $('#task-filter').value;
  const counts = taskData?.counts;
  const visibleAll = counts ? (counts.active || 0) + (counts.done || 0) + (counts.cancelled || 0) : null;
  const map = counts ? { all: visibleAll, active: counts.active || 0, done: counts.done || 0, cancelled: counts.cancelled || 0 } : null;
  $('#task-tabs')?.querySelectorAll('[data-task-state]').forEach(tab => {
    const state = tab.dataset.taskState;
    const active = state === selection;
    tab.classList.toggle('is-active', active);
    tab.setAttribute('aria-selected', String(active));
    if (state === 'active') tab.dataset.hasActive = String(Boolean(map?.active));
    const badge = tab.querySelector('.task-tab-count');
    if (badge && map) badge.textContent = String(map[state] ?? 0);
  });
}

function renderTasks(){
  const search = $('#task-search').value;
  const query = search.trim().toLocaleLowerCase();
  $('#task-search-clear').hidden = !search;
  syncTaskTabs();
  visibleTasks = (taskData?.items || []).filter(job => String(job?.title || '').toLocaleLowerCase().includes(query));
  const selection = $('#task-filter').value;
  const limited = taskData && taskData.items.length < taskData.counts[selection];
  const count = query && visibleTasks.length ? `找到 ${visibleTasks.length} 条记录` : '';
  const notice = limited ? `仅显示最近 ${taskData.items.length} 条记录` : '';
  const resultNote = $('#task-count');
  const resultText = [count, notice].filter(Boolean).join('，');
  if (resultNote.textContent !== resultText) resultNote.textContent = resultText;
  resultNote.hidden = !resultText;
  $('#task-status').textContent = taskError && taskData ? '暂时无法刷新任务记录。' : '';

  const list = $('#task-list');
  const markup = renderTaskGroups(visibleTasks);
  if (markup !== taskListMarkup) {
    const focus = document.activeElement;
    const focusedJob = list.contains(focus) ? focus.closest('.task-row')?.dataset.job : null;
    const selector = focus?.dataset.taskAction ? `[data-task-action="${focus.dataset.taskAction}"]` : 'summary';
    const openJob = list.querySelector('.task-more[open]')?.closest('.task-row').dataset.job;
    taskListMarkup = markup;
    list.innerHTML = markup;
    if (openJob) {
      const menu = list.querySelector(`[data-job="${CSS.escape(openJob)}"] details`);
      if (menu) menu.open = true;
    }
    if (focusedJob) list.querySelector(`[data-job="${CSS.escape(focusedJob)}"] ${selector}`)?.focus({preventScroll:true});
  }

  const empty = $('#task-empty');
  empty.hidden = Boolean(visibleTasks.length);
  if (empty.hidden) return;
  let heading = '正在加载任务…', desc = '', action = '';
  if (!taskData && taskError) {
    heading = '暂时无法读取任务记录';
    desc = '请检查服务连接后重试。';
    action = '<button class="btn" type="button" data-empty-action="reload">重新加载</button>';
  } else if (taskData && query) {
    heading = '没有匹配的任务';
    desc = '换个关键词试试，或清除搜索查看全部任务。';
    action = '<button class="btn" type="button" data-empty-action="clear">清除搜索</button>';
  } else if (taskData && selection !== 'all') {
    heading = '该状态下暂无任务';
    desc = '可以切换到其他状态标签查看历史记录。';
  } else if (taskData) {
    heading = '还没有任务记录';
    desc = '在创作台输入主题或上传文档，几分钟即可生成原生可编辑 PPTX。';
    action = '<button class="btn primary" type="button" data-empty-action="create">立即新建创作</button>';
  }
  if (empty.dataset.content !== heading) {
    empty.dataset.content = heading;
    empty.innerHTML = `<span class="task-empty-icon">${taskIcon('all')}</span><strong>${heading}</strong>${desc ? `<p>${desc}</p>` : ''}${action}`;
  }
}

function renderTaskGroups(jobs){
  if (!jobs.length) return '';
  const today = new Date();
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  const todayKey = today.toDateString();
  const yesterdayKey = yesterday.toDateString();
  const groups = new Map();
  for (const job of jobs) {
    const createdTs = Number.isFinite(job.created) && job.created > 0 ? job.created : Date.now() / 1000;
    const created = new Date(createdTs * 1000);
    const day = created.toDateString();
    if (!groups.has(day)) {
      const options = {month:'long',day:'numeric'};
      if (created.getFullYear() !== today.getFullYear()) options.year = 'numeric';
      const date = created.toLocaleDateString('zh-CN', options);
      const relative = day === todayKey ? '今天' : day === yesterdayKey ? '昨天' : '';
      groups.set(day, {heading:relative ? `${relative}<span>${date}</span>` : date, rows:[]});
    }
    groups.get(day).rows.push(renderTaskRow(job, created));
  }
  return Array.from(groups.values(), ({heading,rows}) =>
    `<section class="task-group"><h3 class="task-day">${heading}<span class="task-day-rule" aria-hidden="true"></span><span class="task-day-count">${rows.length} 项</span></h3><ul>${rows.join('')}</ul></section>`).join('');
}

function taskStatus(job){
  if (job.state === 'done' && job.deliveryStatus !== 'verified') return '交付不可用';
  if (job.state === 'done' && job.reviewPendingPages?.length) return '待复核';
  const labels = {queued:'排队中', preparing:'准备中', running:'制作中', exporting:'发布中',
    stopping:'正在取消', done:'已完成', failed:'失败', cancelled:'已取消'};
  const state = labels[job.state] || job.state;
  const queued = job.state === 'queued' && job.queuePosition > 0 ? `队列第 ${job.queuePosition} 位` : '';
  const stage = !TERMINAL_STATES.has(job.state) && job.stage !== state ? job.stage : '';
  const action = !TERMINAL_STATES.has(job.state) && !queued ? latestLiveActivity(job) : '';
  return [state, queued || action || stage].filter(Boolean).join(' · ');
}

function taskProgress(job){
  if (!['preparing', 'running', 'exporting'].includes(job.state)) return '';
  const value = Number.isFinite(job.progress) ? Math.min(Math.max(job.progress, 0), 1) : 0;
  const pct = Math.round(value * 100);
  return `<div class="task-progress-wrap"><progress class="task-progress" max="1" value="${value}" aria-label="制作进度"></progress><span class="task-progress-pct">${pct}%</span></div>`;
}

function taskTimings(job){
  const labels = {queue:'排队', preparation:'准备', agent:'首轮模型与工具', firstPreview:'启动后首张预览',
    allPagesPreview:'启动后齐页预览', afterAllPages:'齐页后收尾', repair:'成稿修正', delivery:'导出与发布'};
  const chip = (label, elapsed) => {
    if (!Number.isFinite(elapsed) || elapsed < 0) return '';
    const duration = elapsed < 60 ? `${Number(elapsed.toFixed(1))} 秒`
      : `${Math.floor(elapsed / 60)} 分 ${Math.floor(elapsed % 60)} 秒`;
    return `<span class="task-timing-chip"><em>${label}</em>${duration}</span>`;
  };
  const measured = job.workTimings ? {queue:job.timings?.queue, ...job.workTimings} : job.timings;
  const total = job.workTimings && job.finishedAt ? chip('总耗时', job.finishedAt - job.created) : '';
  const stages = total + Object.entries(labels).map(([phase, label]) => chip(label, measured?.[phase])).join('');
  const engine = job.engineTiming;
  const engineDetails = engine ? [
    chip(`模型（${engine.steps} 步）`, engine.modelResponse),
    chip(`工具（${engine.toolCalls} 次）`, engine.toolWall),
    engine.delegationWait > 0 ? chip('等待协作', engine.delegationWait) : '',
  ].join('') : '';
  const all = stages + engineDetails;
  return all ? `<div class="task-timings-grid" aria-label="阶段用时">${all}</div>` : '';
}

function renderTaskDetails(job){
  const createdTs = Number.isFinite(job.created) && job.created > 0 ? job.created : Date.now() / 1000;
  const time = new Date(createdTs * 1000);
  const mode = job.modeLabel || modeRules.get(job.mode)?.label || job.mode || '';
  const pages = job.pageCount || job.pages;
  const recovery = job.id === taskFailure?.id && (job.actions || []).includes('retry');
  const recoveryLabel = retryLabel(job, '重试任务');
  $('#job-details').innerHTML = `<h3>${htmlText(job.title || '')}</h3>
    <div class="task-meta">
      <span class="task-tag">${htmlText(mode)}</span>
      ${job.profile ? `<span class="task-tag task-tag-profile">${htmlText(profileLabels[job.profile] || job.profile)}</span>` : ''}
      <span class="task-state" data-state="${htmlText(job.state)}">${htmlText(taskStatus(job))}</span>
      ${Number.isInteger(pages) && pages > 0 ? `<span class="task-pages">${pages} 页</span>` : ''}
      <time datetime="${time.toISOString()}">${htmlText(timeText(job.created))}</time>
    </div>
    ${taskProgress(job)}${taskTimings(job)}${reviewPendingText(job) ? `<p>${htmlText(reviewPendingText(job))}</p>` : ''}${job.error ? `<p class="task-error">${htmlText(productionError(job))}</p>` : ''}
    ${recovery ? `<button type="button" class="btn primary task-recovery-retry" id="task-failure-retry"${taskBusy.has(job.id) ? ' disabled' : ''}>${recoveryLabel}</button>` : ''}`;
}

function splitTaskTitle(raw){
  const text = String(raw || '').replace(/\s+/g, ' ').trim();
  if (text.length <= 28) return {main: text, rest: ''};
  // 1. 优先按完整句界（。？！）切分主题句与补充要求
  for (const m of text.matchAll(/[。？！]/g)) {
    const end = m.index + 1;
    const rest = text.slice(end).trim();
    if (end >= 12 && end <= 44 && rest.length >= 4) {
      return {main: text.slice(0, m[0] === '。' ? m.index : end), rest};
    }
  }
  // 2. 其次按冒号/分号切分主题与细节要求
  for (const m of text.matchAll(/[：:；;]/g)) {
    const end = m.index + 1;
    const rest = text.slice(end).trim();
    if (m.index >= 14 && m.index <= 40 && rest.length >= 6) {
      return {main: text.slice(0, m.index), rest};
    }
  }
  return {main: text, rest: ''};
}

function renderTaskRow(job, created){
  const actions = {open_conversation:'查看对话',retry_in_conversation:'回对话续做',cancel:'取消任务',
    preview:'预览',download:job.reviewPendingPages?.length ? '下载待复核 PPTX' : '下载 PPTX',open_templates:'查看模板',retry:'重试',remove:job.phase ? '从列表移除':'删除任务'};
  const jobActions = Array.isArray(job.actions) ? job.actions : [];
  const primary = taskPrimaryActions.find(action => jobActions.includes(action));
  const quickDownload = primary === 'preview' && jobActions.includes('download');
  const secondary = jobActions.filter(action => action !== primary && !(quickDownload && action === 'download'));
  const actionButton = (action, emphasized = false) => `<button type="button" class="btn task-action" data-task-action="${action}" ${emphasized ? 'data-emphasis' : ''} ${taskBusy.has(job.id) ? 'aria-disabled="true"' : ''}>
    ${taskActionIcons[action] ? taskIcon(taskActionIcons[action]) : ''}${actions[action]}</button>`;
  const downloadQuickButton = quickDownload
    ? `<button type="button" class="btn task-action task-action-icon" data-task-action="download" aria-label="${htmlText(actions.download)}" title="${htmlText(actions.download)}" ${taskBusy.has(job.id) ? 'aria-disabled="true"' : ''}>${taskIcon('download')}</button>`
    : '';
  const date = created.toLocaleDateString('zh-CN', {year:'numeric',month:'2-digit',day:'2-digit'});
  const clock = created.toLocaleTimeString('zh-CN', {hour:'2-digit',minute:'2-digit',hour12:false});
  const {main, rest} = splitTaskTitle(job.title);
  const pages = job.pageCount || job.pages;
  const statusText = taskStatus(job);
  const unread = job.state === 'done' && job.deliveryStatus === 'verified' && tracked[job.id] && !tracked[job.id].read;
  const tone = job.postprocessAction ? 'postprocess' : (taskModeIcons[job.mode] || 'dialog');
  return `<li class="task-row${unread ? ' is-unread' : ''}" data-job="${htmlText(job.id)}">
    <div class="task-copy">
      <span class="task-type-icon" data-tone="${htmlText(tone)}">${taskIcon(taskModeIcons[job.mode] || 'all')}</span>
      <div class="task-copy-main">
        <button type="button" class="task-title" data-task-action="inspect" title="${htmlText(job.title)}"><span class="task-title-main">${htmlText(main)}</span>${rest ? `<span class="task-title-rest">${htmlText(rest)}</span>` : ''}</button>
        <div class="task-meta">
          <span class="task-tag">${htmlText(job.modeLabel)}</span>
          ${job.profile ? `<span class="task-tag task-tag-profile">${htmlText(profileLabels[job.profile])}</span>` : ''}
          ${unread ? '<span class="task-tag task-tag-new">新完成</span>' : ''}
          ${Number.isInteger(pages) && pages > 0 ? `<span class="task-pages">${pages} 页</span>` : ''}
          <time datetime="${created.toISOString()}" title="${date} ${clock}" aria-label="创建于 ${date} ${clock}">${clock}</time>
        </div>
        ${taskProgress(job)}
        ${job.error ? `<p class="task-error" title="${htmlText(jobError(job))}">${htmlText(jobError(job))}</p>` : ''}
      </div>
    </div>
    <div class="task-side">
      <div class="task-status-col">
        <span class="task-state" data-state="${htmlText(job.state)}" title="${htmlText(statusText)}">${htmlText(statusText)}</span>
      </div>
      <div class="task-actions">
        ${primary ? actionButton(primary, true) : ''}
        ${downloadQuickButton}
        ${secondary.length ? `<details class="task-more">
          <summary class="btn task-action" aria-label="更多操作" title="更多操作">${taskIcon('more')}</summary>
          <div class="task-menu">${secondary.map(action => actionButton(action)).join('')}</div>
        </details>` : ''}
      </div>
    </div>
  </li>`;
}

const taskSearch = $('#task-search');

async function retryTaskJob(id){
  const response = await api('/api/jobs/' + encodeURIComponent(id) + '/retry', 'POST');
  trackJob(response.id, {notifyOnFailure:true});
  taskSearch.value = '';
  toast('重试任务已提交');
}

function clearTaskSearch(){
  taskSearch.value = '';
  taskSearch.focus();
  renderTasks();
}

const recentLive = $('#recent-live');

const recentHistory = $('#recent');

const homeConversation = $('#continue-creation');

const homeConversationLabel = $('#continue-creation-label');

let recentRequest = 0, recentTimer, recentLiveMarkup = '', recentHistoryMarkup = null;

function renderHomeConversation(active, latest){
  const target = active || latest;
  homeConversation.hidden = !target;
  if (!target) return;
  const label = active ? '继续制作对话' : '最近一次制作对话';
  if (homeConversationLabel.textContent !== label) homeConversationLabel.textContent = label;
  homeConversation.dataset.status = active ? 'active' : 'history';
  homeConversation.dataset.conversationId = target.id;
  homeConversation.title = target.title;
}

function recentTurnMarkup(item){
  const live = !TERMINAL_STATES.has(item.state);
  const title = htmlText(item.title);
  const caption = live ? title : `${title} · ${htmlText(timeText(item.updated))}`;
  let status = '';
  if (live) {
    const stateLabel = {queued:'排队中',stopping:'正在停止'}[item.state];
    const phaseLabel = {goal:'梳理目标',design:'拟定方案',revise:'梳理修改',produce:'正在制作'}[item.phase];
    const light = item.phase === 'produce' && !stateLabel ? '<span class="recent-status-light" aria-hidden="true"></span>' : '';
    status = `<span class="recent-status">${light}${stateLabel || phaseLabel || '处理中'}</span>`;
  } else if (item.state === 'failed' && item.retryable) {
    status = '<span class="recent-status">可重试</span>';
  }
  return `<button class="recent-turn${live ? ' recent-turn-live' : ''}" type="button"
    data-state="${htmlText(item.state)}" data-conversation-id="${htmlText(item.id)}" title="${caption}">
    ${status}<span class="recent-title">${caption}</span>
  </button>`;
}

async function loadRecent(){
  clearTimeout(recentTimer);
  if (document.hidden) return;
  const request = ++recentRequest;
  let delay = 15000;
  try {
    const data = await api('/api/conversations?limit=200');
    if (request !== recentRequest || document.hidden) return;
    const items = data.items.filter(item => item.state !== 'failed' || item.retryable);
    const live = items.filter(item => !TERMINAL_STATES.has(item.state));
    const history = items.filter(item => TERMINAL_STATES.has(item.state)).slice(0,6);
    const awaitingReply = items.find(item => item.state === 'done' && item.phase !== 'produce');
    renderHomeConversation(live[0] || awaitingReply, data.items[0]);
    if (live.length) delay = 5000;
    const liveMarkup = live.map(recentTurnMarkup).join('');
    const historyMarkup = history.map(recentTurnMarkup).join('') || '还没有对话';
    if (liveMarkup === recentLiveMarkup && historyMarkup === recentHistoryMarkup) return;

    const focused = document.activeElement?.closest('.recent-turn');
    if (liveMarkup !== recentLiveMarkup) recentLive.innerHTML = recentLiveMarkup = liveMarkup;
    if (historyMarkup !== recentHistoryMarkup) recentHistory.innerHTML = recentHistoryMarkup = historyMarkup;
    recentLive.hidden = !live.length;
    $('#recent-history').hidden = Boolean(live.length && !history.length);
    if (!$('#view-conversation').hidden) syncSidebarActive('conversation');
    if (focused && !focused.isConnected) {
      document.querySelector(`.recent-turn[data-conversation-id="${CSS.escape(focused.dataset.conversationId)}"]`)?.focus({preventScroll:true});
    }
  } catch {
    if (request === recentRequest && recentHistoryMarkup === null) recentHistory.textContent = '对话列表暂时无法读取';
  } finally {
    if (request === recentRequest && !document.hidden) recentTimer = setTimeout(loadRecent, delay);
  }
}

const tracked = localJSON('ppt-studio-tracked-v1');

const tracking = new Map();

const originalTitle = document.title;

const TASK_FAILURE_KEY = 'ppt-studio-live-failure-v1';

let taskFailure = localJSON(TASK_FAILURE_KEY);

let confirmedFailureId = null;

function renderTaskFailure(){
  $('#task-failure').hidden = !taskFailure?.id || taskFailure.id !== confirmedFailureId;
  $('#task-failure-title').textContent = taskFailure?.title || '';
  $('#task-failure-details').textContent = taskFailure?.conversation ? '回对话续做' : '查看详情';
}

async function reconcileTaskFailure(items){
  const id = taskFailure?.id;
  if (!id) return;
  if (items.some(job => job.retryOf === id)) {
    clearTaskFailure(id);
    return;
  }
  let job = items.find(item => item.id === id);
  if (!job) {
    try {
      const response = await fetch('/api/jobs/' + encodeURIComponent(id));
      if (response.status === 403 || response.status === 404) return clearTaskFailure(id);
      if (!response.ok) return;
      job = await response.json();
    } catch { return; }
  }
  if (taskFailure?.id !== id) return;
  if (job.state !== 'failed' || job.hidden || job.nextTurn) return clearTaskFailure(id);
  confirmedFailureId = id;
  renderTaskFailure();
}

function rememberTaskFailure(job){
  const finishedAt = job.finishedAt || Date.now()/1000;
  if (finishedAt < (taskFailure?.finishedAt || 0)) return;
  taskFailure = {id:job.id, title:job.title, finishedAt,
    conversation:job.actions?.includes('retry_in_conversation') ? job.conversation : null};
  confirmedFailureId = job.id;
  try { localStorage.setItem(TASK_FAILURE_KEY, JSON.stringify(taskFailure)); } catch {}
  renderTaskFailure();
}

function clearTaskFailure(id){
  if (!taskFailure?.id || taskFailure.id !== id) return;
  taskFailure = null;
  confirmedFailureId = null;
  try { localStorage.removeItem(TASK_FAILURE_KEY); } catch {}
  renderTaskFailure();
}

let permissionAsked = false;

function askNotification(){
  if (permissionAsked || !('Notification' in window) || Notification.permission !== 'default') return;
  permissionAsked = true;
  try { Notification.requestPermission().catch(() => {}); } catch {}
}

function saveTracked(){
  try {
    const cutoff = Date.now() / 1000 - 14 * 86400;
    const keys = Object.keys(tracked);
    if (keys.length > 100) {
      const stale = keys
        .filter(k => tracked[k]?.terminal && (tracked[k].done || 0) < cutoff)
        .sort((a, b) => (tracked[a]?.done || 0) - (tracked[b]?.done || 0));
      for (const k of stale) delete tracked[k];
      const remaining = Object.keys(tracked).filter(k => tracked[k]?.terminal);
      if (Object.keys(tracked).length > 100) {
        remaining.sort((a, b) => (tracked[a]?.done || 0) - (tracked[b]?.done || 0));
        for (const k of remaining.slice(0, Object.keys(tracked).length - 100)) delete tracked[k];
      }
    }
    localStorage.setItem('ppt-studio-tracked-v1', JSON.stringify(tracked));
  } catch {}
}

function markRead(id, completed = Boolean(tracked[id]?.done)){
  if (!completed || !tracked[id] || tracked[id].read) return;
  tracked[id].read = true;
  saveTracked();
  if (!$('#view-tasks').hidden) renderTasks();
}

function trackJob(id, {notifyOnFailure = false} = {}){
  tracked[id] ||= {};
  if (notifyOnFailure) tracked[id].submitted = true;
  saveTracked();
  if (tracking.has(id)) return;
  let stopped = false;
  let sub = null;
  const finish = () => {
    if (stopped) return;
    stopped = true;
    sub?.unsubscribe();
    tracking.delete(id);
  };
  const update = (job, meta = {}) => {
    if (stopped) return;
    updateProduction(job);
    if (meta.synthetic && (meta.status === 403 || meta.status === 404)) {
      finish();
      delete tracked[id];
      saveTracked();
      return;
    }
    if (!TERMINAL_STATES.has(job.state)) {
      const row = document.querySelector(`.task-row[data-job="${CSS.escape(id)}"] .task-state`);
      if (row) {
        const status = taskStatus(job);
        row.dataset.state = job.state;
        row.title = status;
        if (row.textContent !== status) row.textContent = status;
      }
      notifyOnFailure = true;
      return;
    }
    finish();
    tracked[id] ||= {};
    if (job.state === 'done' && !tracked[id].done) {
      tracked[id].done = job.finishedAt || Date.now()/1000;
      const extraction = job.mode === 'extract';
      const tplCount = Array.isArray(job.artifacts?.templates) ? job.artifacts.templates.length : 0;
      const message = extraction ? `模板提取完成，已入库 ${tplCount} 套模板`
        : job.reviewPendingPages?.length ? 'PPTX 已生成，待复核' : 'PPT 制作完成';
      if (extraction) {
        invalidateTemplates();
        if (!$('#view-templates').hidden) loadTemplates();
      }
      if (document.hidden) {
        document.title = '● ' + message + ' · ' + originalTitle;
        try {
          if ('Notification' in window && Notification.permission === 'granted')
            new Notification(message, {body:job.title || '', tag:id}).onclick = () => window.focus();
        } catch {}
      } else toast(message);
    } else if (job.state === 'failed') {
      const canRecoverConversation = job.agentPhase === 'produce' && !job.nextTurn && job.actions?.includes('retry_in_conversation');
      if (tracked[id].submitted && (!job.agentPhase || canRecoverConversation)) {
        rememberTaskFailure(job);
        if (document.hidden) document.title = '● 任务未完成 · ' + originalTitle;
      }
      if (!job.agentPhase && !document.hidden && (notifyOnFailure || tracked[id].submitted)) toast(jobError(job));
    }
    tracked[id].terminal = true;
    saveTracked();
    if (!$('#view-tasks').hidden) loadTasks();
    if (!$('#view-works').hidden) loadWorks();
    loadRecent();
  };
  sub = subscribeJob(id, update);
  tracking.set(id, { check: () => sub.check(), stop: finish });
}

function mountTasks(){
  $('#task-create').onclick = () => go('home', '创作台');
  $('#task-filter').onchange = () => { taskData = null; syncTaskTabs(); loadTasks(); };
  $('#task-tabs').onclick = event => {
    const tab = event.target.closest('[data-task-state]');
    if (!tab) return;
    const next = tab.dataset.taskState;
    if ($('#task-filter').value === next) return;
    $('#task-filter').value = next;
    taskData = null;
    syncTaskTabs();
    loadTasks();
  };
  $('#job-dialog').addEventListener('close', () => { inspectedTaskId = null; });
  taskSearch.addEventListener('input', renderTasks);
  taskSearch.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !taskSearch.value) return;
    event.preventDefault();
    clearTaskSearch();
  });
  $('#task-search-clear').onclick = clearTaskSearch;
  $('#task-empty').onclick = event => {
    const action = event.target.closest('[data-empty-action]')?.dataset.emptyAction;
    if (action === 'create') go('home', '创作台');
    if (action === 'clear') clearTaskSearch();
    if (action === 'reload') loadTasks();
  };
  document.addEventListener('click', event => {
    for (const menu of $('#task-list').querySelectorAll('.task-more[open]')) {
      if (!menu.contains(event.target)) menu.open = false;
    }
  });
  $('#task-list').addEventListener('toggle', event => {
    const menu = event.target;
    if (!menu.matches('.task-more[open]')) return;
    const {top,bottom} = menu.getBoundingClientRect();
    const stage = menu.closest('.stage').getBoundingClientRect();
    const height = menu.querySelector('.task-menu').offsetHeight + 6;
    menu.dataset.placement = stage.bottom - bottom < height && top - stage.top >= height ? 'above' : 'below';
  }, true);
  $('#task-list').addEventListener('keydown', event => {
    const menu = event.target.closest('.task-more[open]');
    if (event.key !== 'Escape' || !menu) return;
    menu.open = false;
    menu.querySelector('summary').focus();
  });
  $('#task-list').onclick = async event => {
    const button = event.target.closest('[data-task-action]');
    if (!button) return;
    const job = visibleTasks.find(item => item.id === button.closest('.task-row').dataset.job);
    if (!job || taskBusy.has(job.id)) return;
    const action = button.dataset.taskAction;
    if (action === 'inspect') {
      if (!TERMINAL_STATES.has(job.state) && !job.agentPhase) { openProduction(job.id); return; }
      if (!TERMINAL_STATES.has(job.state)) trackJob(job.id);
      markRead(job.id, job.state === 'done');
      inspectedTaskId = job.id;
      renderTaskDetails(job);
      if (!$('#job-dialog').open) $('#job-dialog').showModal();
      return;
    }
    const url = '/api/jobs/' + encodeURIComponent(job.id);
    if (action === 'remove' && !confirm(job.phase ? '从任务列表移除？对话记录仍可访问。' : '删除这条任务记录？已发布的作品仍可访问。')) return;
    if (action === 'retry') askNotification();
    const menu = button.closest('.task-more');
    if (menu) {
      menu.open = false;
      menu.querySelector('summary').focus();
    }
    taskBusy.add(job.id);
    renderTasks();
    try {
      if (action === 'open_conversation' || action === 'retry_in_conversation') {
        await openConversation(job.conversation);
        markRead(job.id, job.state === 'done');
      } else if (action === 'preview' || action === 'download') {
        const artifact = await api(url + '/artifacts');
        if (action === 'preview' && artifact?.slides?.length) {
          const current = job.project ? await api('/api/projects/' + encodeURIComponent(job.project)).catch(() => null) : null;
          if (current?.pptx === artifact.pptx) openProjectWork(current);
          else openWorkPreview(job.title, artifact.slides, artifact.pptx, 0, null,
            { exports: artifact.exports || [], notes: artifact.notes, reviewPendingPages:artifact.reviewPendingPages });
        }
        else if (action === 'download' && artifact.pptx) location.href = workDownloadUrl(artifact.pptx);
        else throw new Error('交付已不可用。');
        markRead(job.id, true);
      } else if (action === 'open_templates') {
        go('templates','模板广场');
        await loadTemplates();
        const template = findTemplate(job.artifacts?.templates);
        if (!template) throw new Error('本次模板暂时无法读取。');
        openDrawer(template);
        markRead(job.id, true);
      } else if (action === 'cancel') {
        const response = await api(url + '/cancel','POST');
        trackJob(job.id);
        toast(response.state === 'cancelled' ? '任务已取消' : '已请求取消任务');
      } else if (action === 'retry') {
        await retryTaskJob(job.id);
      } else if (action === 'remove') {
        await api(url,'DELETE');
        delete tracked[job.id];
        saveTracked();
        toast('任务已移除');
      }
    } catch (error) { toast(error.message || '暂时无法完成该操作，请稍后再试。'); }
    finally { taskBusy.delete(job.id); if (!$('#view-tasks').hidden) loadTasks(); }
  };
  homeConversation.onclick = () => {
    const id = homeConversation.dataset.conversationId;
    if (id) openConversation(id).catch(error => toast(error.message));
  };
  $('.sidebar-conversations').addEventListener('click', event => {
    const button = event.target.closest('.recent-turn');
    if (button) openConversation(button.dataset.conversationId).catch(error => toast(error.message));
  });
  $('#task-failure-details').onclick = async event => {
    const id = taskFailure?.id;
    if (!id) return;
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const response = await fetch('/api/jobs/' + encodeURIComponent(id));
      if (response.status === 403 || response.status === 404) {
        clearTaskFailure(id);
        throw new Error(response.status === 403 ? '无权访问这条任务记录。' : '这条任务记录已不可用。');
      }
      if (!response.ok) throw new Error('暂时无法查看任务详情，请重试。');
      const job = await response.json();
      if (taskFailure?.id !== id || $('#view-tasks').hidden) return;
      if (job.conversation && job.actions?.includes('retry_in_conversation')) {
        await openConversation(job.conversation);
        clearTaskFailure(id);
        return;
      }
      inspectedTaskId = id;
      renderTaskDetails(job);
      if (!$('#job-dialog').open) $('#job-dialog').showModal();
    } catch (error) { toast(error.message); }
    finally { button.disabled = false; }
  };
  $('#task-failure-dismiss').onclick = () => {
    clearTaskFailure(taskFailure?.id);
    taskSearch.focus();
  };
  $('#job-details').onclick = async event => {
    const button = event.target.closest('#task-failure-retry');
    const id = inspectedTaskId;
    if (!button || !id || taskBusy.has(id)) return;
    askNotification();
    taskBusy.add(id);
    button.disabled = true;
    try {
      await retryTaskJob(id);
      clearTaskFailure(id);
      $('#job-dialog').close();
      $('#task-filter').value = 'all';
      if (!$('#view-tasks').hidden) loadTasks();
    } catch (error) { toast(error.message); }
    finally {
      taskBusy.delete(id);
      const retry = $('#task-failure-retry');
      if (retry && inspectedTaskId === id) retry.disabled = false;
    }
  };
  renderTaskFailure();
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      clearTimeout(taskTimer);
      clearTimeout(recentTimer);
      return;
    }
    document.title = originalTitle;
    loadTasks();
    loadRecent();
    for (const observer of tracking.values()) observer.check();
  });
  observeAccountReset(({ reason } = {}) => {
    clearTimeout(taskTimer);
    clearTimeout(recentTimer);
    taskRequest += 1;
    recentRequest += 1;
    taskData = null;
    taskError = false;
    taskListMarkup = '';
    visibleTasks = [];
    inspectedTaskId = null;
    recentLiveMarkup = '';
    recentHistoryMarkup = null;
    taskFailure = null;
    confirmedFailureId = null;
    for (const key of Object.keys(tracked)) delete tracked[key];
    for (const observer of [...tracking.values()]) observer.stop?.();
    tracking.clear();
    renderTaskFailure();
    if (homeConversation) homeConversation.hidden = true;
    if ($('#job-dialog')?.open) $('#job-dialog').close();
    if (reason === 'switch') {
      loadRecent();
      if (!$('#view-tasks')?.hidden) loadTasks();
    }
  });
}

export {
  askNotification,
  loadRecent,
  loadTasks,
  markRead,
  mountTasks,
  taskTimer,
  trackJob,
  tracked,
  tracking,
};

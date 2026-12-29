// Creation controls, options, model quota and task submission.

import { api, csrfHeaders, fetchWithTimeout, handleUnauthorized, loadSession, observeAccountReset, observeSession } from './api.js';
import { go } from './app.js';
import { renderAttach, sourceNames, uploadsPending } from './attachments.js';
import {
  creation, renderConversationStatus, renderCreation, saveCreation,
  submittingCreation, welcomeCreation,
} from './conversation.js';
import { openProduction } from './production.js';
import { S } from './state.js';
import { askNotification, trackJob } from './tasks.js';
import { CANVAS_TEXT, findTemplateById, loadTemplates, selectTemplate, templateRatio, templateTitle } from './templates.js';
import { $, htmlText, isPopoverOpen, safeHidePopover, safeShowPopover, toast } from './utils.js';

const CREATE_GUIDE_DISMISSED_KEY = 'ppt-studio-create-guide-dismissed';

const STARTER_STYLE_NAMES = {
  'consulting-decision': '方案决策汇报',
  'solution-proposal': '客户解决方案',
  'workshop-teaching': '工作坊与实操教学',
  'product-launch': '产品发布演示',
};

let activeStarter = null;

function isCreateGuideDismissed(){
  try { return localStorage.getItem(CREATE_GUIDE_DISMISSED_KEY) === '1'; } catch { return false; }
}

function syncGuideBanner(){
  const banner = $('#home-guide-banner');
  if (!banner) return;
  banner.hidden = !modeAllowsOptions(S.mode) || isCreateGuideDismissed();
}

function clearStarterSuggestion(){
  activeStarter = null;
  document.querySelectorAll('.starter-chip.is-active').forEach(btn => btn.classList.remove('is-active'));
  const box = $('#starter-suggestion');
  if (box) {
    box.hidden = true;
    box.replaceChildren();
  }
}

function syncStarterSuggestion(){
  const box = $('#starter-suggestion');
  if (!box) return;
  const accepts = modeRules.get(S.mode)?.acceptsTemplate !== false;
  if (!activeStarter || !accepts || !modeAllowsUrls(S.mode)) {
    box.hidden = true;
    if (!accepts || !modeAllowsUrls(S.mode)) {
      document.querySelectorAll('.starter-chip.is-active').forEach(btn => btn.classList.remove('is-active'));
    }
    return;
  }
  const { styleId, reason, label } = activeStarter;
  const cached = findTemplateById('style', styleId);
  const styleName = cached ? templateTitle(cached) : (STARTER_STYLE_NAMES[styleId] || styleId);
  const currentStyle = S.templates.find(t => t.kind === 'style');
  const alreadyPicked = Boolean(currentStyle && (currentStyle.id === styleId || currentStyle.path.endsWith('/' + styleId)));
  const actionHtml = alreadyPicked
    ? `<span class="starter-done-tag">✓ 已搭配「${htmlText(styleName)}」</span>`
    : `<button type="button" class="starter-apply-btn" data-apply-starter-style="${htmlText(styleId)}">${currentStyle ? '替换为该打法' : '一键加上'}</button>`;
  box.innerHTML = `
    <span class="starter-suggestion-copy">
      <span aria-hidden="true">💡</span>
      <span>做「${htmlText(label)}」推荐搭配 <strong>内容打法 · ${htmlText(styleName)}</strong>：${htmlText(reason)}</span>
    </span>
    <span class="starter-suggestion-actions">
      ${actionHtml}
      <button type="button" class="starter-dismiss-btn" data-dismiss-starter aria-label="收起推荐">✕</button>
    </span>`;
  box.hidden = false;
}

const profileSelections = new Map();

let modelBeforeImage = null;

let imageModelChoice = 'deepseek-flash';

const profileLabels = {quick: '快速制作', standard: '深度制作'};

const profileInputs = document.querySelectorAll('[name="production-profile"]');

const ANIM_ORDER = ['fade', 'auto', 'custom', 'none'];

const ANIM_LABELS = { fade: '柔和淡入', auto: '自动递进', custom: '逐页定制', none: '无动画' };

let catalogs = null;

let styleGroup = '全部';

let styleIndex = new Map();

let policyAllowedModels = null;

let policyAllowAiImage = true;

function syncModelPolicy(){
  const select = $('#pp-model');
  if (!select) return;
  let firstEnabled = null;
  for (const option of [...select.options]) {
    if (!option.dataset.baseLabel) option.dataset.baseLabel = option.textContent;
    const allowed = !policyAllowedModels || policyAllowedModels.includes(option.value);
    option.disabled = !allowed;
    option.textContent = allowed ? option.dataset.baseLabel : `${option.dataset.baseLabel}（管理员已关闭）`;
    if (allowed && !firstEnabled) firstEnabled = option.value;
  }
  const currentOption = select.selectedOptions[0];
  if (currentOption?.disabled && firstEnabled) {
    select.value = firstEnabled;
  }
}

function applySessionPolicy(session){
  const restricted = Boolean(session && session.authMode && session.authMode !== 'local' && !session.isAdmin && session.policy);
  policyAllowedModels = restricted && Array.isArray(session.policy.allowedModels) && session.policy.allowedModels.length
    ? session.policy.allowedModels : null;
  policyAllowAiImage = restricted ? session.policy.allowAiImage !== false : true;
  if (!policyAllowAiImage && S.options.imageUsage.includes('ai')) {
    S.options.imageUsage = S.options.imageUsage.filter(item => item !== 'ai');
  }
  syncModelPolicy();
  syncOptionControls();
  syncParamsBadge();
}

/* 模式切换 */
const MODE_HINT = {
  dialog: '描述你要做的 PPT，例如主题、受众和希望讲清楚的内容…',
  edit:   '上传要修改的原稿 .pptx，说明要改哪几页、改成什么…',
  extract: '上传参考文件。提交后会提炼风格并自动登记入库…',
  doc: '上传文档或粘贴网页链接，描述目标后生成 PPT…',
  image: '上传页面图片，重建为可编辑的 PPT…',
  beautify: '上传旧稿 PPTX，选择想要的视觉风格与增强项…'
};

function modeAllowsOptions(m){
  return m === 'dialog' || m === 'doc' || m === 'beautify';
}

function modeAllowsUrls(m){
  return m === 'dialog' || m === 'doc';
}

function selectedProfile(rule){
  return profileSelections.get(rule?.mode) || rule?.defaultProfile || (rule?.flow === 'dialog' ? 'standard' : undefined);
}

function setMode(m){
  const prompt = $('#prompt');
  if (m !== S.mode && prompt.value === QUICK[S.mode]?.text) prompt.value = '';
  const prevMode = S.mode;
  S.mode = m;
  const rule = modeRules.get(m);
  const profile = selectedProfile(rule);
  $('#profile-picker').hidden = !rule?.profiles?.length;
  if (!rule?.profiles?.length) $('#profile-help-panel').close();
  profileInputs.forEach(input => { input.checked = input.value === profile; });
  if (m === 'image') {
    const modelInput = $('#pp-model');
    const previousModel = modelInput.value;
    if (prevMode !== 'image') {
      modelBeforeImage = previousModel;
      modelInput.value = imageModelChoice;
    }
    if (rule?.models?.length && (!rule.models.includes(modelInput.value) || modelInput.selectedOptions[0]?.disabled)) {
      const candidates = rule.models.filter(id => !policyAllowedModels || policyAllowedModels.includes(id));
      if (candidates.length) {
        modelInput.value = candidates.includes('deepseek-flash') ? 'deepseek-flash' : candidates[0];
      }
    }
    if (modelInput.value !== previousModel) {
      toast(`图片转 PPT 已切换至支持读图的模型 ${modelInput.selectedOptions[0]?.textContent || ''}`);
    }
  } else if (prevMode === 'image' && m !== 'image' && modelBeforeImage) {
    imageModelChoice = $('#pp-model').value;
    $('#pp-model').value = modelBeforeImage;
    modelBeforeImage = null;
  }
  const allowOpts = modeAllowsOptions(m);
  const allowUrls = modeAllowsUrls(m);
  capBar.hidden = !allowOpts;
  if (!allowOpts) {
    queueCapTooltip(null);
    capGuide.hidePopover();
  }
  $('#chip-style').hidden = !allowOpts;
  $('#chip-templates').hidden = rule?.acceptsTemplate === false;
  $('#chip-url').hidden = !allowUrls;
  if (!allowUrls) {
    $('#url-bar').hidden = true;
    $('#chip-url').setAttribute('aria-expanded', 'false');
  }
  const modeDetail = m === 'image' ? ' · 需要支持读图的模型' : (m === 'doc' ? ' 或网页链接' : '');
  const label = m === 'dialog' ? '新建演示' : rule?.label;
  $('#mode-rule').textContent = rule ? `${label} · ${rule.requiresSource ? '需要 ' + rule.extensions.join(' ') : '可选材料'}${modeDetail}`
    : '素材规则尚未加载 · 点击重试';
  document.querySelectorAll('[data-quick]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.quick === m)));
  const sendLabel = profile === 'standard' || (!rule && m === 'dialog') ? '开始规划' : '开始制作';
  $('#send').title = sendLabel;
  $('#send-label').textContent = sendLabel;
  document.querySelectorAll('.tab').forEach(t => {
    const active = t.dataset.mode === m;
    t.classList.toggle('on', active);
    t.setAttribute('aria-pressed', String(active));
  });
  prompt.placeholder = MODE_HINT[m] || MODE_HINT.dialog;
  syncGuideBanner();
  syncOptionControls();
  renderAttach();
}

/* 快捷入口：切换模式并预填提示 */
const QUICK = {
  doc:      { mode: 'doc',   text: '把这份文档做成内部培训 PPT，页数按材料决定。' },
  image:    { mode: 'image',    text: '把这些页面图片重建为可编辑的 PPT。' },
  beautify: { mode: 'beautify', text: '保持原文、页数与页序不变，重新设计这套旧稿的视觉。' }
};

/* 能力字典 & 视觉风格画廊 */
function styleLabel(id){
  if (!id || id === 'auto') return 'AI 自动';
  return styleIndex.get(id)?.label || id;
}

function fillSelect(sel, items, current, extraAuto = null){
  const list = extraAuto ? [extraAuto, ...items] : items;
  sel.innerHTML = list.map(it => `<option value="${htmlText(it.id)}">${htmlText(it.label)}</option>`).join('');
  if ([...sel.options].some(o => o.value === current)) sel.value = current;
}

function optionUnavailable(key, model, managed){
  if ((key === 'ai' || key === 'img:ai') && !policyAllowAiImage)
    return '管理员已关闭 AI 配图功能，请使用网络搜图或上传自带图片。';
  const caps = catalogs?.capabilities;
  if (!caps) return '';
  if ((key === 'ai' || key === 'img:ai') && !caps.image_gen?.ready)
    return '当前生图服务尚未配置完成。';
  if (key === 'visualReview') {
    if (!caps.visual_review) return '视觉巡检需要 Playwright 和 Chromium。';
    if (Array.isArray(caps.visual_review_models) && !caps.visual_review_models.includes(model))
      return '当前模型无法读取巡检截图，请选用支持读图的模型。';
  }
  if (key === 'narrationAudio' && caps.narration &&
      !(managed ? caps.narration.edge : Object.values(caps.narration).some(Boolean)))
    return '当前制作流程的旁白服务尚未就绪。';
  return '';
}

function syncOptionControls(){
  syncModelPolicy();
  const opts = S.options;
  const caps = catalogs?.capabilities;
  const managed = selectedProfile(modeRules.get(S.mode)) === 'standard' && ['dialog','doc'].includes(S.mode);
  capBar.querySelectorAll('[data-cap]').forEach(btn => {
    const key = btn.dataset.cap;
    const unavailable = optionUnavailable(key, $('#pp-model').value, managed);
    const active = key === 'ai' || key === 'web' ? opts.imageUsage.includes(key) : Boolean(opts[key]);
    let ready = '';
    let note = unavailable;
    if (caps && key === 'web') {
      ready = caps.image_search?.pexels || caps.image_search?.pixabay ? 'green' : 'amber';
      if (ready === 'amber') note = '当前使用开放图库搜图。';
    } else if (caps && ['ai','visualReview','narrationAudio'].includes(key)) {
      ready = unavailable ? 'red' : 'green';
    } else if (key === 'ai' && !policyAllowAiImage) {
      ready = 'red';
    }
    btn.setAttribute('aria-pressed', String(active));
    btn.setAttribute('aria-disabled', String(Boolean(unavailable && !active)));
    btn.classList.toggle('is-muted', Boolean(unavailable && !active));
    if (ready) btn.dataset.ready = ready; else delete btn.dataset.ready;
    if (note) btn.dataset.helpNote = note; else delete btn.dataset.helpNote;
  });
  const animBtn = $('#cap-anim');
  if (animBtn) {
    const anim = opts.animations || 'fade';
    animBtn.setAttribute('aria-pressed', String(anim !== 'none'));
    animBtn.querySelector('span').textContent = '动画：' + (ANIM_LABELS[anim] || anim);
  }
  if (capTipAnchor) showCapTooltip(capTipAnchor);
  const hasStyle = Boolean(opts.visualStyle && opts.visualStyle !== 'auto');
  $('#chip-style').classList.toggle('has-value', hasStyle);
  $('#chip-style-label').textContent = hasStyle ? '风格 · ' + styleLabel(opts.visualStyle) : '视觉风格';
  $('#pp-purpose').value = opts.deliveryPurpose || 'balanced';
  $('#pp-narrative').value = opts.narrativeMode || 'auto';
  $('#pp-authoring').value = opts.authoring || 'universal';
  $('#pp-authoring').disabled = !modeAllowsUrls(S.mode);
  $('#pp-icons').value = opts.iconStyle || 'auto';
  $('#pp-voice').value = opts.narrationVoice || 'auto';
  $('#pp-voice').disabled = !opts.narrationAudio;
  syncHomeQuota();
}

async function loadCatalogs(){
  try {
    catalogs = await api('/api/catalogs');
    styleIndex = new Map();
    for (const grp of (catalogs.visualStyles || [])) {
      for (const item of (grp.items || [])) {
        styleIndex.set(item.id, { ...item, group: grp.group });
      }
    }
    if (catalogs.canvas?.length) {
      fillSelect($('#pp-ratio'), catalogs.canvas.map(c => ({ id: c.id, label: c.label })), S.ratio);
      for (const c of catalogs.canvas) CANVAS_TEXT[c.id] = c.label.replace(/^PPT\s+/, '');
    }
    if (catalogs.deliveryPurposes?.length) fillSelect($('#pp-purpose'), catalogs.deliveryPurposes, S.options.deliveryPurpose);
    if (catalogs.narrativeModes?.length) fillSelect($('#pp-narrative'), catalogs.narrativeModes, S.options.narrativeMode, { id: 'auto', label: 'AI 自动判断' });
    if (catalogs.icons?.length) fillSelect($('#pp-icons'), catalogs.icons, S.options.iconStyle, { id: 'auto', label: 'AI 自动匹配' });
    if (catalogs.voices?.length) fillSelect($('#pp-voice'), catalogs.voices, S.options.narrationVoice);
    syncOptionControls();
    renderAttach();
  } catch {}
}

function renderStyleGallery(){
  const groups = catalogs?.visualStyles || [];
  const tabs = ['全部', ...groups.map(g => g.group)];
  if (!tabs.includes(styleGroup)) styleGroup = '全部';
  $('#style-tabs').innerHTML = tabs.map(name =>
    `<button type="button" class="style-tab" data-style-group="${htmlText(name)}" aria-pressed="${name === styleGroup}">${htmlText(name)}</button>`).join('');
  const cards = [];
  if (styleGroup === '全部') {
    cards.push(`<button type="button" class="scard" data-style-id="auto" aria-pressed="${S.options.visualStyle === 'auto'}">
      <div class="scard-preview"><span class="scard-auto">✨ AI 自动推荐<br><small style="font-weight:400;color:var(--mute)">按主题与受众自动匹配风格</small></span></div>
      <div class="scard-info"><strong>AI 自动推荐</strong><span>不锁定具体风格，由策划按内容调性匹配</span></div>
    </button>`);
  }
  for (const grp of groups) {
    if (styleGroup !== '全部' && grp.group !== styleGroup) continue;
    for (const item of grp.items) {
      cards.push(`<button type="button" class="scard" data-style-id="${htmlText(item.id)}" aria-pressed="${S.options.visualStyle === item.id}">
        <div class="scard-preview">${item.preview ? `<img src="${htmlText(item.preview)}" alt="${htmlText(item.label)}" loading="lazy">` : `<span class="scard-auto">${htmlText(item.label)}</span>`}</div>
        <div class="scard-info"><strong>${htmlText(item.label)}</strong><span>${htmlText(item.desc)}</span></div>
      </button>`);
    }
  }
  $('#style-grid').innerHTML = cards.length ? cards.join('') : '<p class="empty">风格画廊暂未加载，请刷新页面重试。</p>';
}

const styleDialog = $('#style-dialog');

/* 能力开关条 */
const capBar = $('#cap-strip');

const capGuide = $('#cap-help-panel');

const capGuideTrigger = $('#cap-help-trigger');

const capTip = $('#cap-tooltip');

const CAP_ANIMATION_HINTS = {
  fade: '翻页时整页柔和淡入。',
  auto: '标题、图表等按规则依次入场。',
  custom: 'AI 按每页内容安排对象特效。',
  none: '放映时使用静态页面。'
};

let capTipAnchor = null;

let capTipTimer = 0;

function placeCapHint(layer, anchor){
  if (!anchor.getClientRects().length) { safeHidePopover(layer); return; }
  const gutter = 12;
  const gap = 8;
  const rect = anchor.getBoundingClientRect();
  const viewport = document.documentElement;
  if (rect.bottom <= 0 || rect.top >= viewport.clientHeight) { safeHidePopover(layer); return; }
  const isGuide = layer === capGuide;
  const edge = isGuide ? rect : capBar.getBoundingClientRect();
  const above = edge.top - gap - gutter;
  const below = viewport.clientHeight - edge.bottom - gap - gutter;
  layer.style.maxHeight = '';
  const {width, height} = layer.getBoundingClientRect();
  const preferBelow = isGuide || edge.bottom - rect.bottom < rect.top - edge.top;
  const useBelow = preferBelow ? below >= height || below > above : above < height && below > above;
  const room = useBelow ? below : above;
  const center = rect.left + rect.width / 2;
  const left = Math.max(gutter, Math.min(isGuide ? rect.left : center - width / 2,
    viewport.clientWidth - width - gutter));
  if (isGuide && room < height) {
    layer.style.maxHeight = `${viewport.clientHeight - gutter * 2}px`;
    layer.style.top = `${(viewport.clientHeight - layer.offsetHeight) / 2}px`;
  } else {
    layer.style.top = `${useBelow ? edge.bottom + gap : Math.max(gutter, edge.top - gap - height)}px`;
  }
  layer.style.left = `${left}px`;
  layer.dataset.placement = useBelow ? 'below' : 'above';
  layer.style.setProperty('--cap-tip-arrow', `${Math.max(10, Math.min(width - 10, center - left))}px`);
}

function showCapTooltip(pill){
  if (!pill || capBar.hidden || isPopoverOpen(capGuide)) {
    capTipAnchor = null;
    safeHidePopover(capTip);
    return;
  }
  const description = document.getElementById(pill.getAttribute('aria-describedby'))?.textContent || '';
  const animation = CAP_ANIMATION_HINTS[S.options.animations || 'fade'];
  capTip.querySelector('span').textContent = pill.id === 'cap-anim' && animation ? animation + ' 点击切换动画方式。' : description;
  const note = capTip.querySelector('small');
  note.textContent = pill.dataset.helpNote || '';
  note.hidden = !note.textContent;
  capTipAnchor = pill;
  if (!isPopoverOpen(capTip)) safeShowPopover(capTip);
  placeCapHint(capTip, pill);
}

function queueCapTooltip(pill, delay = 0){
  clearTimeout(capTipTimer);
  if (delay) capTipTimer = setTimeout(() => showCapTooltip(pill), delay);
  else showCapTooltip(pill);
}

function refreshCapHelp(){
  queueCapTooltip(null);
  if (isPopoverOpen(capGuide)) placeCapHint(capGuide, capGuideTrigger);
}

/* 制作参数 */
function syncParamsBadge(){
  const custom = Boolean(
    S.pages ||
    (S.ratio && S.ratio !== 'ppt169') ||
    (S.options.deliveryPurpose && S.options.deliveryPurpose !== 'balanced') ||
    (S.options.narrativeMode && S.options.narrativeMode !== 'auto') ||
    S.options.authoring === 'freeform' ||
    (S.options.iconStyle && S.options.iconStyle !== 'auto') ||
    ($('#pp-model').value && $('#pp-model').value !== 'kimi')
  );
  $('#chip-params').classList.toggle('has-value', custom);
}

function clearVisualStyle(){ S.options.visualStyle = 'auto'; syncOptionControls(); renderAttach(); }

let modelQuota = {};

function quotaUntil(model){
  const timestamp = modelQuota[model];
  return timestamp > Date.now()/1000 ? timestamp : null;
}

function quotaTime(until){
  return new Intl.DateTimeFormat('zh-CN', {month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit',
    second:'2-digit', hourCycle:'h23', timeZone:'Asia/Shanghai'}).format(until * 1000);
}

function availableModels(mode, options){
  const permitted = modeRules.get(mode)?.models;
  return [...$('#pp-model').options].filter(o =>
    !o.disabled && (!policyAllowedModels || policyAllowedModels.includes(o.value)) &&
    !quotaUntil(o.value) && (!permitted || permitted.includes(o.value)) &&
    !(options?.visualReview && optionUnavailable('visualReview', o.value)));
}

function renderQuotaNotice(box, model, mode, options){
  const until = quotaUntil(model);
  box.hidden = !until;
  if (!until) return null;
  const alternative = availableModels(mode, options).find(option => option.value !== model);
  const name = [...$('#pp-model').options].find(option => option.value === model)?.textContent || model;
  box.querySelector('span').textContent = `${name} 的额度预计在 ${quotaTime(until)} 恢复（北京时间）。`;
  const button = box.querySelector('button');
  button.hidden = !alternative;
  if (alternative) button.textContent = '切换至 ' + alternative.textContent;
  return alternative?.value;
}

function syncHomeQuota(){
  renderQuotaNotice($('#home-quota'), $('#pp-model').value, S.mode, S.options);
}

/* 提交任务 */
async function submitJob(payload, _csrfRetried = false){
  await loadSession().catch(() => null);
  const response = await fetchWithTimeout('/api/jobs', {
    method: 'POST', headers: csrfHeaders({'Content-Type': 'application/json'}), body: JSON.stringify(payload)
  }, 30000);
  const job = await response.json().catch(() => ({}));
  if (handleUnauthorized(response, job)) throw new Error('登录状态已过期，正在前往登录…');
  if (response.status === 403 && job?.error?.code === 'csrf_failed' && !_csrfRetried) {
    const refreshed = await loadSession({ force: true }).catch(() => null);
    if (refreshed?.csrfToken) return submitJob(payload, true);
  }
  if (response.status === 503 || response.status === 429) refreshHealth();
  if (!response.ok || !job.id) throw new Error(job.error?.message || '没能提交任务，请重试。');
  try { localStorage.setItem('lastJob', job.id); } catch {}
  refreshHealth();
  return job;
}

/* 任务中心、对话恢复和完成提醒 */
const modeRules = new Map();

const HELP_MODE_DESC = {
  dialog: '从主题、提纲或参考资料出发，支持快速直出或两段确认深度制稿。',
  doc: '将 Word、PDF、表格、Markdown 或网页链接整理为结构化演示文稿。',
  image: '把截图或设计稿拆解还原为分层、文字可编辑的原生 PPTX。',
  beautify: '严格保留原稿文字、页数与数据，全面升级版式与视觉品质。',
  edit: '原生往返编辑旧稿，精准修改指定页，未改页面与母版逐字节保留。',
  extract: '从参考稿提炼可复用模板并自动入库「模板广场」，供后续套用。',
};

function renderHelpModes(items){
  const box = $('#help-modes');
  if (!box) return;
  box.innerHTML = items.map(rule => {
    const title = rule.mode === 'dialog' ? '新建演示' : rule.label;
    const desc = HELP_MODE_DESC[rule.mode] || '';
    const pills = rule.requiresSource
      ? rule.extensions.map(ext => `<span class="help-ext">${htmlText(ext)}</span>`).join('')
        + (rule.mode === 'doc' ? '<span class="help-ext is-free">网页链接</span>' : '')
      : '<span class="help-ext is-free">纯描述 / 任意参考资料 / 网页链接</span>';
    return `<article class="help-mode-card">
      <div class="help-mode-top">
        <strong>${htmlText(title)}</strong>
        <button type="button" class="help-mode-go" data-help-mode="${htmlText(rule.mode)}">去使用 →</button>
      </div>
      <p class="help-mode-desc">${htmlText(desc)}</p>
      <div class="help-mode-exts">${pills}</div>
    </article>`;
  }).join('');
}

function renderHelpCapabilities(health){
  const box = $('#help-capabilities');
  if (!box || !health) return;
  const caps = health.capabilities || {};
  const img = caps.image_gen || {};
  const narr = caps.narration || {};
  const items = [
    {
      name: '智能创作引擎',
      state: health.engine?.available ? 'ready' : 'off',
      badge: health.engine?.available ? '已就绪' : '暂不可用',
      desc: health.engine?.available ? '策划对话与整稿生成服务运行正常，支持多任务排队执行。' : '创作服务暂不可用，请稍后刷新或联系管理员。',
    },
    {
      name: 'AI 配图与图片重建',
      state: img.ready ? 'ready' : 'off',
      badge: img.ready ? '已就绪' : '未开启',
      desc: img.ready
        ? (img.reference_edit ? '支持 AI 生成主视觉配图，并支持「图片转 PPT」分层重建。' : '支持 AI 生成配图；当前未开启参考图编辑能力。')
        : '暂未开启生图服务，可使用网络搜图或上传自带图片。',
    },
    {
      name: '视觉巡检与多格式导出',
      state: caps.visual_review ? 'ready' : 'off',
      badge: caps.visual_review ? '已就绪' : '未开启',
      desc: caps.visual_review ? '支持导出前自动检查排版瑕疵，并支持导出多页 PDF 与高清 PNG。' : '暂未开启页面渲染服务，可正常导出原生 PPTX。',
    },
    {
      name: '原图文字识别',
      state: caps.ocr ? 'ready' : 'warn',
      badge: caps.ocr ? '已就绪' : '标准模式',
      desc: caps.ocr ? '支持自动提取截图与设计稿中的文字，提升「图片转 PPT」还原效率。' : '将由视觉模型直接识别图片内容并还原为可编辑文本。',
    },
    {
      name: 'AI 旁白配音',
      state: narr.edge ? 'ready' : 'off',
      badge: narr.edge ? '已就绪' : '未开启',
      desc: narr.edge ? '支持制稿时自动合成逐页语音旁白，或在作品预览中一键补配。' : '暂未开启语音合成服务，可正常生成逐页文字演讲备注。',
    },
    {
      name: '网络高清搜图',
      state: 'ready',
      badge: '已就绪',
      desc: '支持按页面主题自动检索免版权实景照片作为配图素材。',
    },
  ];
  box.innerHTML = items.map(item => `
    <div class="help-cap-item is-${item.state}">
      <span class="help-cap-dot" aria-hidden="true"></span>
      <div class="help-cap-meta">
        <div class="help-cap-row"><strong>${htmlText(item.name)}</strong><span class="help-cap-badge">${htmlText(item.badge)}</span></div>
        <p>${htmlText(item.desc)}</p>
      </div>
    </div>`).join('');
}

let modeRequest;

async function loadModes(){
  if (modeRules.size) return;
  if (!modeRequest) modeRequest = api('/api/modes').then(data => {
    data.items.forEach(rule => modeRules.set(rule.mode, rule));
    $('#file').accept = data.uploadExtensions.join(',');
    renderHelpModes(data.items);
    setMode(S.mode);
  }).finally(() => { modeRequest = null; });
  return modeRequest;
}

async function refreshHealth(){
  try {
    const session = await loadSession({ force: true }).catch(() => null);
    let health = null;
    if (session && session.authMode && session.authMode !== 'local') {
      health = {
        storage: session.storage || 'sqlite',
        engine: session.engine || { available: true },
        capabilities: session.capabilities || {},
      };
    } else {
      health = await api('/api/health');
    }
    $('#storage-note').hidden = health.storage !== 'degraded';
    modelQuota = health.capabilities?.model_quota || {};
    syncHomeQuota();
    renderHelpCapabilities(health);
    if (creation && !$('#view-conversation').hidden) renderConversationStatus();
    if (catalogs && health.capabilities) {
      catalogs.capabilities = health.capabilities;
      syncOptionControls();
    }
  } catch {}
}

function mountCreate(){
  profileInputs.forEach(input => input.onchange = () => {
    profileSelections.set(S.mode, input.value);
    setMode(S.mode);
  });
  (() => {
    const panel = $('#profile-help-panel');
    const btns = document.querySelectorAll('[data-profile-help]');
    const items = panel.querySelectorAll('[data-help-item]');
    btns.forEach(btn => {
      btn.onclick = () => {
        btns.forEach(control => control.setAttribute('aria-expanded', String(control === btn)));
        items.forEach(item => item.classList.toggle('is-active', item.dataset.helpItem === btn.dataset.profileHelp));
        btn.focus({preventScroll:true});
        if (!panel.open) panel.showModal();
      };
    });
    $('#profile-help-close').onclick = () => panel.close();
    panel.addEventListener('click', event => {
      if (event.target !== panel) return;
      const frame = panel.getBoundingClientRect();
      if (event.clientX < frame.left || event.clientX > frame.right ||
          event.clientY < frame.top || event.clientY > frame.bottom) panel.close();
    });
    panel.addEventListener('close', () => {
      if (!panel.open) btns.forEach(btn => btn.setAttribute('aria-expanded', 'false'));
    });
  })();
  (() => {
    const guideDialog = $('#create-guide-dialog');
    const openGuide = () => {
      if (guideDialog && !guideDialog.open) guideDialog.showModal();
    };
    $('#open-create-guide')?.addEventListener('click', openGuide);
    $('#home-guide-more')?.addEventListener('click', openGuide);
    $('#home-guide-dismiss')?.addEventListener('click', () => {
      try { localStorage.setItem(CREATE_GUIDE_DISMISSED_KEY, '1'); } catch {}
      syncGuideBanner();
      toast('已收起提示，随时可点右上角「搭配指南」查看');
    });
    $('#create-guide-close')?.addEventListener('click', () => guideDialog?.close());
    $('#create-guide-done')?.addEventListener('click', () => guideDialog?.close());
    $('#create-guide-goto-templates')?.addEventListener('click', () => {
      guideDialog?.close();
      go('templates', '模板广场');
    });
    guideDialog?.addEventListener('click', event => {
      if (event.target !== guideDialog) return;
      const frame = guideDialog.getBoundingClientRect();
      if (event.clientX < frame.left || event.clientX > frame.right ||
          event.clientY < frame.top || event.clientY > frame.bottom) guideDialog.close();
    });
    syncGuideBanner();
  })();
  document.querySelectorAll('.tab').forEach(t => { t.onclick = () => setMode(t.dataset.mode); });
  document.querySelectorAll('[data-quick]').forEach(b => {
    b.onclick = () => {
      const q = QUICK[b.dataset.quick];
      setMode(q.mode);
      const prompt = $('#prompt');
      if (!prompt.value.trim()) prompt.value = q.text;
      prompt.focus();
      const label = b.querySelector('strong')?.textContent.trim() || b.textContent.trim();
      toast('已切换为「' + label + '」');
    };
  });
  document.querySelectorAll('[data-starter]').forEach(b => {
    b.onclick = () => {
      if (!['dialog', 'doc'].includes(S.mode)) setMode('dialog');
      const prompt = $('#prompt');
      prompt.value = b.dataset.starter;
      prompt.focus();
      prompt.setSelectionRange(prompt.value.length, prompt.value.length);
      document.querySelectorAll('.starter-chip.is-active').forEach(btn => btn.classList.remove('is-active'));
      b.classList.add('is-active');
      const styleId = b.dataset.starterStyle;
      if (styleId) {
        activeStarter = {
          styleId,
          reason: b.dataset.starterReason || '按专业内容结构组织大纲与证据',
          label: b.textContent.trim(),
        };
        syncStarterSuggestion();
      } else {
        clearStarterSuggestion();
      }
    };
  });
  $('#starter-suggestion')?.addEventListener('click', async event => {
    if (event.target.closest('[data-dismiss-starter]')) {
      clearStarterSuggestion();
      return;
    }
    const applyBtn = event.target.closest('[data-apply-starter-style]');
    if (!applyBtn || applyBtn.disabled) return;
    const styleId = applyBtn.dataset.applyStarterStyle;
    applyBtn.disabled = true;
    applyBtn.textContent = '加载中…';
    try {
      await loadTemplates();
      const tpl = findTemplateById('style', styleId);
      if (!tpl) {
        toast('未找到该内容打法模板，可前往模板广场手动选择。');
        syncStarterSuggestion();
        return;
      }
      selectTemplate(tpl);
      syncStarterSuggestion();
      toast('已搭配内容打法：' + templateTitle(tpl));
    } catch {
      toast('加载模板失败，请稍后重试。');
      syncStarterSuggestion();
    }
  });
  $('#chip-templates').onclick = () => go('templates', '模板广场');
  observeSession(applySessionPolicy);
  observeAccountReset(({ reason } = {}) => {
    if (reason !== 'switch') return;
    S.sources = [];
    S.templates = [];
    S.urls = [];
    clearStarterSuggestion();
    renderAttach();
  });
  $('#prompt').addEventListener('keydown', event => {
    if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
      event.preventDefault();
      $('#send').click();
    }
  });
  $('#chip-style').onclick = async () => {
    if (!catalogs) await loadCatalogs();
    renderStyleGallery();
    if (!styleDialog.open) styleDialog.showModal();
  };
  $('#style-dialog-close').onclick = () => styleDialog.close();
  styleDialog.addEventListener('click', event => {
    if (event.target === styleDialog) styleDialog.close();
  });
  $('#style-tabs').addEventListener('click', event => {
    const btn = event.target.closest('[data-style-group]');
    if (!btn) return;
    styleGroup = btn.dataset.styleGroup;
    renderStyleGallery();
  });
  $('#style-grid').addEventListener('click', event => {
    const card = event.target.closest('[data-style-id]');
    if (!card) return;
    S.options.visualStyle = card.dataset.styleId;
    syncOptionControls();
    renderAttach();
    styleDialog.close();
    toast(S.options.visualStyle === 'auto' ? '已恢复为 AI 自动匹配风格' : '已选视觉风格：' + styleLabel(S.options.visualStyle));
  });
  capBar.querySelectorAll('.cap-pill').forEach(pill => {
    pill.addEventListener('pointerenter', event => {
      if (event.pointerType !== 'touch') queueCapTooltip(pill, 180);
    });
    pill.addEventListener('pointerleave', event => {
      if (event.pointerType !== 'touch' && !pill.matches(':focus-visible')) queueCapTooltip(null, 160);
    });
    pill.addEventListener('focus', () => {
      if (pill.matches(':focus-visible')) queueCapTooltip(pill);
    });
    pill.addEventListener('blur', () => {
      if (capTipAnchor === pill && !pill.matches(':hover')) showCapTooltip(null);
    });
  });
  capTip.addEventListener('pointerenter', () => clearTimeout(capTipTimer));
  capTip.addEventListener('pointerleave', () => {
    if (!capTipAnchor?.matches(':focus-visible')) queueCapTooltip(null, 160);
  });
  capGuide.addEventListener('beforetoggle', event => {
    if (event.newState === 'open') queueCapTooltip(null);
  });
  capGuide.addEventListener('toggle', () => {
    if (isPopoverOpen(capGuide)) placeCapHint(capGuide, capGuideTrigger);
  });
  window.addEventListener('resize', refreshCapHelp);
  document.addEventListener('scroll', event => {
    if (event.target !== capGuide) refreshCapHelp();
  }, true);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') queueCapTooltip(null);
  });
  capBar.addEventListener('click', event => {
    const animBtn = event.target.closest('#cap-anim');
    if (animBtn) {
      const idx = ANIM_ORDER.indexOf(S.options.animations || 'fade');
      S.options.animations = ANIM_ORDER[(idx + 1) % ANIM_ORDER.length];
      syncOptionControls();
      renderAttach();
      return;
    }
    const pill = event.target.closest('[data-cap]');
    if (!pill) return;
    const key = pill.dataset.cap;
    const unavailable = pill.getAttribute('aria-disabled') === 'true';
    if (unavailable) { toast(pill.dataset.helpNote); return; }
    if (key === 'ai' || key === 'web') {
      const list = new Set(S.options.imageUsage);
      if (list.has(key)) list.delete(key);
      else {
        list.delete('none');
        list.add(key);
      }
      S.options.imageUsage = [...list];
    } else {
      const next = !S.options[key];
      S.options[key] = next;
      if (key === 'narrationAudio' && next) {
        S.options.speakerNotes = true;
        toast('已开启 AI 旁白，演讲备注同步启用。');
      } else if (key === 'speakerNotes' && !next && S.options.narrationAudio) {
        S.options.narrationAudio = false;
        toast('关闭演讲备注后已同步关闭 AI 旁白');
      }
    }
    syncOptionControls();
  });
  $('#chip-params').onclick = event => {
    const panel = $('#params');
    panel.hidden = !panel.hidden;
    event.currentTarget.setAttribute('aria-expanded', String(!panel.hidden));
  };
  $('#pp-model').onchange = () => { syncOptionControls(); syncParamsBadge(); };
  $('#pp-pages').oninput = e => { S.pages = e.target.value ? parseInt(e.target.value, 10) : null; syncParamsBadge(); };
  $('#pp-ratio').onchange = e => { S.ratio = e.target.value; renderAttach(); };
  $('#pp-purpose').onchange = e => { S.options.deliveryPurpose = e.target.value; syncParamsBadge(); };
  $('#pp-narrative').onchange = e => { S.options.narrativeMode = e.target.value; syncParamsBadge(); };
  $('#pp-authoring').onchange = e => { S.options.authoring = e.target.value; renderAttach(); };
  $('#pp-icons').onchange = e => { S.options.iconStyle = e.target.value; syncParamsBadge(); };
  $('#pp-voice').onchange = e => { S.options.narrationVoice = e.target.value; };
  $('#home-quota button').onclick = () => {
    const model = renderQuotaNotice($('#home-quota'), $('#pp-model').value, S.mode, S.options);
    if (!model) return;
    $('#pp-model').value = model;
    syncOptionControls();
    $('#send').focus();
  };
  $('#conversation-quota button').onclick = () => {
    if (!creation) return;
    const settings = creation.settings;
    const model = renderQuotaNotice($('#conversation-quota'), settings.model, settings.mode, settings.options);
    if (!model) return;
    settings.model = model;
    saveCreation();
    renderCreation(false);
    toast('本轮将使用 ' + [...$('#pp-model').options].find(o => o.value === model).textContent);
  };
  $('#send').onclick = async () => {
    const text = $('#prompt').value.trim();
    if (!text) { toast('先说一句你要做什么'); $('#prompt').focus(); return; }
    if (uploadsPending) { toast('请等待材料上传完成。'); return; }
    const rule = modeRules.get(S.mode);
    if (!rule) { toast('模式规则加载失败，请点击重试。'); return; }
    const hasDocUrl = S.mode === 'doc' && S.urls.length > 0;
    if (rule.requiresSource && !S.sources.length && !hasDocUrl) {
      toast(`「${rule.label}」需要先上传 ${rule.extensions.join(' ')}${S.mode === 'doc' ? ' 或添加网页链接' : ''}`); return;
    }
    if (rule.maxSources && S.sources.length > rule.maxSources) {
      toast(`「${rule.label}」需要一份原稿 PPTX。`); return;
    }
    const model = $('#pp-model').value;
    if (policyAllowedModels && !policyAllowedModels.includes(model)) {
      $('#params').hidden = false;
      $('#chip-params').setAttribute('aria-expanded', 'true');
      $('#pp-model').focus();
      toast('管理员暂未开放所选模型，请改用其他可用模型。'); return;
    }
    if (quotaUntil(model)) { syncHomeQuota(); $('#home-quota button').focus(); return; }
    if (S.mode === 'image' && catalogs?.capabilities?.image_gen?.reference_edit === false) {
      toast('图片转 PPT 需要先配置支持参考图编辑的图像服务。'); return;
    }
    if (rule.models && !rule.models.includes(model)) {
      $('#params').hidden = false;
      $('#chip-params').setAttribute('aria-expanded', 'true');
      $('#pp-model').focus();
      toast('图片转 PPT 需要支持读图的模型。'); return;
    }
    const invalid = S.sources.find(path => !rule.extensions.includes(path.slice(path.lastIndexOf('.')).toLowerCase()));
    if (invalid) { toast(`「${rule.label}」不支持材料 ${sourceNames[invalid] || invalid.split('/').pop()}`); return; }
    const profile = selectedProfile(rule);
    const planning = profile === 'standard';
    const chosenTemplates = rule.acceptsTemplate === false ? [] : S.templates;
    const templatePaths = chosenTemplates.map(t => t.path);
    const sendOptions = modeAllowsOptions(S.mode) ? { ...S.options, imageUsage: [...S.options.imageUsage] } : {};
    const managed = planning && ['dialog','doc'].includes(S.mode);
    for (const key of ['ai','visualReview','narrationAudio']) {
      if (!(key === 'ai' ? sendOptions.imageUsage?.includes('ai') : sendOptions[key])) continue;
      const unavailable = optionUnavailable(key, model, managed);
      if (unavailable) { toast(unavailable); return; }
    }
    if (!planning) askNotification();
    const settings = {
      mode: S.mode, profile, model,
      sources: [...S.sources],
      urls: modeAllowsUrls(S.mode) ? [...S.urls] : [],
      template: templatePaths[0] || null,
      templates: templatePaths,
      pages: $('#pp-pages').disabled ? null : S.pages,
      ratio: rule.sourceLayout ? null : templateRatio() || S.ratio,
      options: sendOptions
    };
    if (planning) {
      if (submittingCreation) { toast('正在发送消息，稍后可新建。'); return; }
      welcomeCreation(text, {
        ...settings,
        templateName: chosenTemplates[0] ? templateTitle(chosenTemplates[0]) : null,
        templateNames: chosenTemplates.map(t => ({ path: t.path, kind: t.kind, name: templateTitle(t) })),
        sourceNames: { ...sourceNames }
      });
      $('#prompt').value = '';
      clearStarterSuggestion();
      return;
    }
    $('#send').disabled = true;
    try {
      const job = await submitJob({ ...settings, prompt: text });
      trackJob(job.id, {notifyOnFailure:true});
      toast('任务已提交');
      $('#prompt').value = '';
      clearStarterSuggestion();
      $('#task-search').value = '';
      openProduction(job.id);
    } catch (error) { toast(error.message); }
    finally { $('#send').disabled = false; }
  };
  $('#mode-rule').onclick = () => loadModes().catch(() => toast('模式规则加载失败，请点击重试。'));
}

export {
  ANIM_LABELS,
  availableModels,
  catalogs,
  clearVisualStyle,
  loadCatalogs,
  loadModes,
  modeAllowsOptions,
  modeAllowsUrls,
  modeRules,
  mountCreate,
  optionUnavailable,
  profileLabels,
  quotaUntil,
  refreshHealth,
  renderQuotaNotice,
  setMode,
  styleLabel,
  syncHomeQuota,
  syncParamsBadge,
  syncStarterSuggestion,
};

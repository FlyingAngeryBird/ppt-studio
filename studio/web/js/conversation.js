// Conversation state, confirmation cards and the conversational preview.

import { api, csrfHeaders, fetchWithTimeout, handleUnauthorized, loadSession, observeAccountReset } from './api.js';
import { go, syncSidebarActive } from './app.js';
import { mountConversationProgress, renderConversationProgress } from './conversation-progress.js';
import { bindFileDrop, shortUrl, uploadOneFile } from './attachments.js';
import {
  ANIM_LABELS, catalogs, modeRules, optionUnavailable, profileLabels, quotaUntil,
  refreshHealth, renderQuotaNotice, styleLabel, syncHomeQuota,
} from './create.js';
import { openCurrentWork } from './editor.js';
import { bindDraftCopy } from './draft-copy.js';
import {
  activeCreationOutputJob, currentStageIndex, drawMilestones, formatStagePageBadge, latestLiveActivity,
  milestonePlaceholder, openProduction, productionCompareLabels, productionExpectedPages,
  productionHeadline, productionJob, productionKnownTotal, productionProgressPercent,
  productionSourceUrl, renderCreationActivity, renderFilmstrip, renderProduction,
  renderProductionLightbox, renderStageLiveBoard, renderStageLiveDock, thinkingDetail,
} from './production.js';
import { mountResearch, updateResearch } from './conversation-research.js';
import { subscribeJob } from './sse.js';
import { DEFAULT_OPTIONS, TERMINAL_STATES, previewState } from './state.js';
import { askNotification, loadRecent, markRead, trackJob } from './tasks.js';
import { CANVAS_TEXT, TEMPLATE_KINDS } from './templates.js';
import { $, htmlText, jobError, retryLabel, reviewPendingText, toast } from './utils.js';
import { workSlideUrl } from './works.js';
import {
  bindDraft, coverageText, createDraft, draftPage, draftSection, draftThesis, editPayload, invalidateDraft, previewDraft, reviewText, syncDraftAction
} from './draft-edits.js';

const CREATION_KEY = 'pptStudioAgentConversation';

const CREATION_QUEUE_KEY = 'pptStudioConversationQueues';

const CREATION_MESSAGE_LIMIT = 32000;

const creationQueues = readCreationQueues();

let creation = readCreation();

let submittingCreation = false;

let conversationRequest = 0;

let creationError = '';

let stopFollowingCreation = () => {};

let materialTarget = null;
let materialUpload = null;
let failedMaterialUpload = null;
let materialNotice = '';

function readCreation(){
  try {
    const saved = JSON.parse(sessionStorage.getItem(CREATION_KEY));
    return saved?.turns?.length && saved.settings ? saved : null;
  } catch { return null; }
}

function readCreationQueues(){
  try {
    return new Map(Object.entries(JSON.parse(sessionStorage.getItem(CREATION_QUEUE_KEY)) || {}));
  } catch { return new Map(); }
}

function saveCreationQueue(current){
  const id = current?.conversationId || current?.job?.conversation || current?.job?.id;
  if (!id) return;
  if (current.queued?.length || current.materialDraft) {
    creationQueues.set(id, {messages: [...current.queued], attempt: current.queueAttempt || null, hold: Boolean(current.holdQueue),
      ...(current.materialDraft ? {materialDraft: current.materialDraft} : {})});
  } else if (!creationQueues.delete(id)) {
    return;
  }
  try { sessionStorage.setItem(CREATION_QUEUE_KEY, JSON.stringify(Object.fromEntries(creationQueues))); } catch {}
}

function saveCreation(){
  try {
    if (creation) sessionStorage.setItem(CREATION_KEY, JSON.stringify(creation));
    else sessionStorage.removeItem(CREATION_KEY);
  } catch {}
}

function resetConversationState({ reason } = {}){
  conversationRequest += 1;
  stopFollowingCreation();
  creation = null;
  $('#creation-turns')?.replaceChildren();
  $('#creation-research')?.replaceChildren();
  proposalState = null;
  creationError = '';
  resetMaterialControls();
  submittingCreation = false;
  creationQueues.clear();
  previewState.creationPage = null;
  previewState.creationFilmstripKey = '';
  previewState.creationLastPageCount = 0;
  try {
    sessionStorage.removeItem(CREATION_KEY);
    sessionStorage.removeItem(CREATION_QUEUE_KEY);
  } catch {}
  if (reason !== 'logout' && !$('#view-conversation')?.hidden) go('home', '创作台');
}

function welcomeCreation(text, settings){
  conversationRequest += 1;
  stopFollowingCreation();
  proposalState = null;
  creation = { turns: [], settings, job: null, output: null, queued: [], queueAttempt: null, drawerOpen: false };
  creationError = '';
  resetMaterialControls();
  previewState.creationPage = null;
  $('#creation-input').value = '';
  go('conversation', '制作对话');
  sendCreation('message', text);
}

function activeCreation(){
  return submittingCreation || Boolean(creation?.job && !TERMINAL_STATES.has(creation.job.state));
}

function producingCreation(){
  return creation?.job?.agentPhase === 'produce' && !TERMINAL_STATES.has(creation.job.state);
}

function resetMaterialControls(){
  materialTarget = null;
  materialUpload = null;
  failedMaterialUpload = null;
  materialNotice = '';
}

function setMaterialEdits(edits){
  creation.materialDraft = edits.length ? {id: crypto.randomUUID(), edits} : null;
  saveCreationQueue(creation);
  saveCreation();
  renderCreation();
}

function materialSummary(change){
  if (change.action === 'replace') return `${change.previousName} 已替换为 ${change.name}`;
  return `${change.action === 'remove' ? '已移除' : '已添加'} ${change.name}`;
}

function renderMaterialControls(){
  const draft = creation.materialDraft;
  const sources = creation.settings.sources || [];
  const mode = creation.settings.mode;
  const busy = activeCreation();
  const locked = submittingCreation || Boolean(materialUpload || draft?.wait);
  const rows = sources.map(path => ({from: path, to: path,
    name: creation.settings.sourceNames?.[path] || path.split('/').pop(), edited: false}));
  for (const [index, edit] of (draft?.edits || []).entries()) {
    const old = rows.find(row => row.from === edit.from);
    if (old) Object.assign(old, {to:edit.to, name:edit.name || old.name, edited:true, index});
    else rows.push({...edit, edited:true, index});
  }
  const list = $('#creation-materials');
  list.hidden = !rows.length;
  list.innerHTML = rows.map(row => {
    const action = row.edited ? (!row.from ? '待添加' : row.to ? '待替换' : '待移除') : '';
    const named = htmlText(row.name);
    const disabled = locked ? 'disabled' : '';
    const control = row.edited
      ? `<button type="button" data-material-undo="${row.index}" aria-label="撤销 ${named} 的变更" ${disabled}>撤销</button>`
      : `<button type="button" data-material-replace="${htmlText(row.from)}" aria-label="替换 ${named}" ${disabled}>替换</button>
         <button type="button" data-material-remove="${htmlText(row.from)}" aria-label="移除 ${named}" ${disabled}>移除</button>`;
    return `<span class="atag" ${action ? 'data-pending' : ''}><b class="material-name" title="${named}">${named}</b>${action ? `<small>${action}</small>` : ''}${control}</span>`;
  }).join('');
  const add = $('#creation-material-add');
  add.disabled = locked || !creation.job?.id;
  add.querySelector('span').textContent = mode === 'beautify' && sources.length ? '替换原稿' : '添加资料';
  const missingSource = draft && ['doc', 'beautify'].includes(mode) && !rows.some(row => row.to) &&
    !(mode === 'doc' && creation.settings.urls?.length);
  $('#creation-material-status').textContent = materialNotice || (draft?.wait ? '本轮结束后将提交资料。' :
    missingSource ? '请添加一份资料，或撤销移除。' :
    draft && busy ? '本轮使用原资料。你可以在本轮结束后用新资料继续。' :
    draft?.edits.some(edit => edit.from) ? '提交后会用当前资料重新梳理制作目标。' : '');
  $('#creation-material-retry').hidden = !failedMaterialUpload || locked;
  $('#creation-material-stop').hidden = !(draft && !locked && !missingSource && producingCreation() && creation.job.actions?.includes('cancel'));
  $('#creation-material-unschedule').hidden = !draft?.wait;
  const send = $('#creation-send');
  send.disabled = locked || Boolean(missingSource);
  send.textContent = !draft ? '发送' : busy ? '本轮结束后继续' :
    draft.edits.some(edit => edit.from && edit.to) ? '替换并继续' : '更新资料并继续';
}

function openMaterialPicker(path = null){
  if (!creation?.job || materialUpload || creation.materialDraft?.wait || submittingCreation) return;
  materialTarget = path || (creation.settings.mode === 'beautify' ? creation.settings.sources?.[0] || null : null);
  const input = $('#creation-material-file');
  input.accept = modeRules.get(creation.settings.mode)?.extensions?.join(',') || '';
  input.multiple = !materialTarget && creation.settings.mode !== 'beautify';
  input.click();
}

async function uploadConversationFiles(files, target = null){
  if (!files.length || !creation?.job || materialUpload || creation.materialDraft?.wait || submittingCreation) return;
  const current = creation;
  if (current.settings.mode === 'beautify') target ||= current.settings.sources?.[0] || null;
  if ((target || current.settings.mode === 'beautify') && files.length !== 1) {
    materialNotice = '请选择一份文件替换原资料。';
    renderMaterialControls();
    return;
  }
  const operation = materialUpload = {current};
  const edits = [...(current.materialDraft?.edits || [])];
  const failed = [];
  let errorMessage = '';
  failedMaterialUpload = null;
  $('#creation-start').hidden = true;
  for (const file of files) {
    if (current !== creation || materialUpload !== operation) break;
    materialNotice = `正在上传 ${file.name}…`;
    renderMaterialControls();
    try {
      await loadSession().catch(() => null);
      const { r, d } = await uploadOneFile(file);
      if (handleUnauthorized(r, d) || current !== creation || materialUpload !== operation) break;
      if (!r.ok || !d.path) throw new Error(d.error?.message || '文件上传失败，请重试。');
      if (target) {
        const prior = edits.findIndex(edit => edit.from === target);
        if (prior !== -1) edits.splice(prior, 1);
      }
      edits.push({from: target, to:d.path, name:d.name || file.name});
    } catch (error) {
      failed.push(file);
      errorMessage = `${file.name} · ${error.message || '上传中断，请重试。'}`;
    }
  }
  if (materialUpload !== operation) return;
  materialUpload = null;
  if (current !== creation) return;
  materialNotice = errorMessage;
  failedMaterialUpload = failed.length ? {files: failed, target} : null;
  if (edits.length > (current.materialDraft?.edits?.length || 0) || (!failed.length && target)) setMaterialEdits(edits);
  else renderCreation();
}

function sendMaterialDraft(text){
  const draft = creation.materialDraft;
  const previous = draft.attempt || creation.job.id;
  draft.wait = null;
  if (quotaUntil(creation.settings.model)) {
    $('#creation-input').value = text;
    saveCreationQueue(creation);
    saveCreation();
    renderCreation();
    return;
  }
  draft.attempt = previous;
  saveCreationQueue(creation);
  sendCreation('message', text, [], previous, draft);
}

function flushConversation(){
  if (activeCreation() || materialUpload || !creation?.job?.id) return;
  const draft = creation.materialDraft;
  if (draft?.wait && draft.wait.jobId === creation.job.id) sendMaterialDraft(draft.wait.text);
  else if (!draft) flushCreationQueue();
}

async function scheduleMaterialDraft(text, stop = false){
  const current = creation;
  const draft = current.materialDraft;
  const job = current.job;
  draft.wait = {jobId: job.id, text};
  saveCreationQueue(current);
  saveCreation();
  renderCreation();
  if (!stop) return;
  try {
    await api('/api/jobs/' + encodeURIComponent(job.id) + '/cancel', 'POST');
  } catch (error) {
    if (creation !== current || current.materialDraft !== draft || !draft.wait) return;
    if (error.status === 409) {
      await openConversation(current.conversationId, false).catch(() => null);
      return;
    }
    draft.wait = null;
    materialNotice = error.message || '暂时无法停止制作，资料改动已保留。';
    if (!$('#creation-input').value) $('#creation-input').value = text;
    saveCreationQueue(current);
    saveCreation();
    renderCreation();
  }
}

function showCreationDrawer(open, focus = false){
  if (!creation) return;
  creation.drawerOpen = open;
  saveCreation();
  renderCreationPreview();
  if (focus) $(open ? '#creation-drawer-close' : '#creation-drawer-toggle').focus();
}

function productionError(job){
  const detail = jobError(job);
  return job.checkpointPages > 0 ? `${detail} 已保留 ${job.checkpointPages} 页草稿。` : detail;
}

function appendCreationReply(current, job){
  const text = job.message || (job.agentPhase === 'produce' ? 'PPT 已完成。' : '');
  if (text) current.turns.push({ role: 'agent', text, phase: job.agentPhase, state: job.state,
    jobId:job.id, researchProgress:job.researchProgress, reviewPendingPages:job.reviewPendingPages });
}

let proposalState = null;

function initProposalState(job, settings){
  const prop = job?.proposal;
  if (!job || !prop || typeof prop !== 'object') { proposalState = null; return null; }
  if (proposalState && proposalState.jobId === job.id) return proposalState;
  const opts = { ...DEFAULT_OPTIONS, ...(settings?.options || {}), imageUsage: [...(settings?.options?.imageUsage || DEFAULT_OPTIONS.imageUsage)] };
  if (prop.kind === 'goal' || job.agentPhase === 'goal' || job.resetGoal) {
    proposalState = {
      jobId: job.id,
      kind: 'goal',
      values: {
        audience: prop.audience || '',
        intent: prop.intent || '',
        coreMessage: prop.coreMessage || '',
        decision: prop.decision || '',
        hypothesis: prop.hypothesis || '',
        deliveryContext: prop.deliveryContext || '',
        knowledgeScope: '',
        canvas: prop.canvas || settings?.ratio || 'ppt169',
        pages: prop.pages ?? settings?.pages ?? ''
      }
    };
  } else if (prop.kind === 'design') {
    proposalState = {
      jobId: job.id,
      kind: 'design',
      selectedDirection: Number.isInteger(prop.selectedDirection) ? prop.selectedDirection : 0,
      directions: Array.isArray(prop.directions) ? prop.directions : [],
      outline: Array.isArray(prop.outline) ? prop.outline : [],
      blueprint: prop.blueprint,
      draft: prop.blueprint ? createDraft(prop.review, job.planCoverage) : null,
      pageTitles: new Map(),
      themes: prop.themes || {},
      layouts: prop.layouts || {},
      summary: prop.summary || '',
      expertStyles: prop.expertStyles || {},
      options: { ...opts, ...(prop.expertStyle ? { expertStyle: prop.expertStyle } : {}),
        ...(prop.blueprint?.theme ? { theme: opts.theme || prop.blueprint.theme } : {}) }
    };
  } else {
    proposalState = null;
  }
  return proposalState;
}

function blueprintData(slide){
  const { chart, table, metrics } = slide;
  let columns, rows, label;
  if (Array.isArray(chart?.categories) && Array.isArray(chart.series)) {
    label = '图表数据';
    columns = ['分类', ...chart.series.map(s => s.name)];
    rows = chart.categories.map((category, i) => [category, ...chart.series.map(s => s.values?.[i])]);
  } else if (Array.isArray(table?.columns) && Array.isArray(table.rows)) {
    label = '表格数据';
    ({ columns, rows } = table);
  } else if (Array.isArray(metrics) && metrics.length) {
    label = '关键指标';
    columns = ['指标', '数值'];
    rows = metrics.map(m => [m.label, m.value]);
  } else return '';
  return `<div class="blueprint-data" tabindex="0" role="region" aria-label="第${Number(slide.page)}页${label}">
    <table><thead><tr>${columns.map(c => `<th scope="col">${htmlText(c)}</th>`).join('')}</tr></thead>
    <tbody>${rows.map(row => `<tr>${row.map(c => `<td>${htmlText(c ?? '—')}</td>`).join('')}</tr>`).join('')}</tbody></table>
  </div>`;
}

export function renderBlueprint(deck, themes, layouts, theme, titles = new Map(), draft = null){
  if (!deck || !Array.isArray(deck.sections)) return '';
  const themeMap = themes && typeof themes === 'object' ? themes : {};
  const layoutMap = layouts && typeof layouts === 'object' ? layouts : {};
  const themeOptions = Object.entries(themeMap).map(([id, entry]) => {
    const selected = id === theme;
    const colors = Array.isArray(entry?.colors) ? entry.colors : [];
    return `<button type="button" class="dir-card" data-blueprint-theme="${htmlText(id)}" aria-pressed="${selected}" ${entry?.unavailable ? `disabled title="${htmlText(entry.unavailable)}"` : ''}>
      <span class="dir-swatches">${colors.filter(c => /^#[a-f0-9]{6}$/i.test(c)).map(c => `<i style="background:${c}"></i>`).join('')}</span>
      <strong>${htmlText(entry?.label || id)}</strong>
    </button>`;
  }).join('');
  const sections = deck.sections.map(section => {
    const slides = Array.isArray(section?.slides) ? section.slides : [];
    return `<section class="blueprint-section">
    ${draftSection(section, draft)}
    <ol start="${Number(slides[0]?.page || 1)}">
      ${slides.map(slide => {
        const blocks = Array.isArray(slide?.blocks) ? slide.blocks : [];
        const page = Number(slide.page);
        const title = titles.get(page) ?? slide.title;
        return `<li><details${titles.has(page) || draft?.active.has(page) ? ' open' : ''}><summary>
        <strong>${htmlText(title)}</strong><span class="blueprint-layout">${htmlText(layoutMap[slide.layout] || slide.layout || '')}</span>
      </summary>
      <div class="blueprint-edit">
        <input aria-label="第${page}页标题" data-page-title="${page}" value="${htmlText(title)}" maxlength="100">
        <button type="button" data-restore-title ${titles.has(page) ? '' : 'disabled'}>还原</button>
      </div>
      ${draftPage(slide, draft, `<p>${htmlText(slide.lead || '')}</p>${blueprintData(slide)}
      ${blocks.map(block => {
        const evidence = Array.isArray(block?.evidence) ? block.evidence : [];
        return `<p><b>${htmlText(block?.heading || '')}</b> ${htmlText(block?.body || '')}
        <small>${htmlText(block?.anchor || '')}${evidence.map(entry => ` · ${htmlText(entry?.id || '')} (${entry?.role === 'primary' ? '主论据' : '背景'})`).join('')}</small></p>`;
      }).join('')}
      ${slide.takeaway ? `<p><b>决策启示</b> ${htmlText(slide.takeaway)}</p>` : ''}
      ${slide.notes ? `<p><b>讲稿补充</b> ${htmlText(slide.notes)}</p>` : ''}`)}
      </details></li>`;
      }).join('')}
    </ol>
  </section>`;
  }).join('');
  return `<div class="blueprint">
    ${draftThesis(deck.thesis || '', draft)}
    <div class="dir-grid" role="group" aria-label="视觉主题">${themeOptions}</div>
    ${sections}
  </div>`;
}

function renderProposalCard(job, settings){
  const card = $('#proposal-card');
  const canConfirm = job?.state === 'done' && job.approvalReady && !activeCreation();
  if (!canConfirm || !job.proposal) {
    card.hidden = true;
    card.replaceChildren();
    return;
  }
  const st = initProposalState(job, settings);
  if (!st) { card.hidden = true; card.replaceChildren(); return; }
  card.hidden = false;
  if (st.kind === 'goal') {
    const v = st.values;
    const canvasOpts = (catalogs?.canvas?.length ? catalogs.canvas : Object.entries(CANVAS_TEXT).map(([id, label]) => ({ id, label })))
      .map(c => `<option value="${htmlText(c.id)}"${c.id === v.canvas ? ' selected' : ''}>${htmlText(c.label)}</option>`).join('');
    card.innerHTML = `
      <div class="proposal-card-head">
        <strong>结构化目标确认卡</strong>
        <span>可直接微调后再点下方「确认制作目标」</span>
      </div>
      <div class="proposal-fields">
        <label>目标受众<input type="text" data-prop-field="audience" value="${htmlText(v.audience)}" placeholder="例如：公司管理层 / 客户决策者"></label>
        <label>沟通目的<input type="text" data-prop-field="intent" value="${htmlText(v.intent)}" placeholder="例如：争取项目立项与预算审批"></label>
        ${job.proposal.decision ? `
          <label>要做的决定<input type="text" maxlength="320" data-prop-field="decision" value="${htmlText(v.decision)}"></label>
          <label>待验证假设<input type="text" maxlength="320" data-prop-field="hypothesis" value="${htmlText(v.hypothesis)}"></label>`
          : `<label style="grid-column:1/-1">核心观点<input type="text" data-prop-field="coreMessage" value="${htmlText(v.coreMessage)}" placeholder="一句话讲清楚整份演示的核心结论"></label>`}
        <label>使用场景<input type="text" data-prop-field="deliveryContext" value="${htmlText(v.deliveryContext)}" placeholder="例如：会议室投影演示 · 均衡商务"></label>
        <label>事实范围<select data-prop-field="knowledgeScope">
          <option value=""${v.knowledgeScope === '' ? ' selected' : ''}>按材料核对</option>
          <option value="internal"${v.knowledgeScope === 'internal' ? ' selected' : ''}>仅内部安排</option>
          <option value="fictional"${v.knowledgeScope === 'fictional' ? ' selected' : ''}>纯虚构创作</option>
        </select></label>
        <label>画布与页数<div style="display:grid;grid-template-columns:1.3fr .7fr;gap:6px">
          <select data-prop-field="canvas">${canvasOpts}</select>
          <input type="number" min="1" max="60" data-prop-field="pages" value="${htmlText(v.pages)}" placeholder="自动页数">
        </div></label>
      </div>`;
    card.querySelectorAll('[data-prop-field]').forEach(el => {
      const sync = () => { st.values[el.dataset.propField] = el.value; };
      el.oninput = sync;
      el.onchange = sync;
    });
    return;
  }
  if (st.kind === 'design') {
    const dirsHtml = st.directions.length ? `
      <div class="dir-grid">${st.directions.map((d, i) => {
        const swatches = ['bg', 'primary', 'accent', 'text'].map(k => d.palette?.[k]).filter(Boolean);
        return `<button type="button" class="dir-card" data-prop-dir="${i}" aria-pressed="${i === st.selectedDirection}">
          ${swatches.length ? `<span class="dir-swatches">${swatches.map(c => `<i style="background:${c}"></i>`).join('')}</span>` : ''}
          <strong>${htmlText(d.name)}${i === 0 ? ' · 推荐' : ''}</strong>
          ${d.note ? `<small>${htmlText(d.note)}</small>` : ''}
          ${d.fonts || d.visualStyle ? `<small>${htmlText([d.visualStyle ? styleLabel(d.visualStyle) : '', d.fonts].filter(Boolean).join(' · '))}</small>` : ''}
        </button>`;
      }).join('')}</div>` : '';
    const outlineHtml = st.outline.length ? `
      <details class="proposal-outline" open>
        <summary>逐页大纲（共 ${st.outline.length} 页）</summary>
        <ol>${st.outline.map(p => `<li><b>${htmlText(p.title)}</b>${p.focus ? `<span>${htmlText(p.focus)}</span>` : ''}${p.evidence ? `<span>论据 · ${htmlText(p.evidence)}</span>` : ''}${p.carrier ? `<span>构图 · ${htmlText(p.carrier)}</span>` : ''}</li>`).join('')}</ol>
      </details>` : '';
    const o = st.options;
    const managed = ['dialog','doc'].includes(settings?.mode) && !job.delivery;
    const toggleItems = [
      ['speakerNotes', '演讲备注', Boolean(o.speakerNotes)],
      ['nativeCharts', '原生图表', Boolean(o.nativeCharts)],
      ['visualReview', '视觉巡检', Boolean(o.visualReview)],
      ['narrationAudio', 'AI 旁白', Boolean(o.narrationAudio)],
      ['img:ai', 'AI 配图', o.imageUsage.includes('ai')],
      ['img:web', '网络搜图', o.imageUsage.includes('web')]
    ];
    card.innerHTML = `
      <div class="proposal-card-head">
        <strong>方案与视觉确认卡</strong>
        <span>选定视觉方向与交付选项后点击开始制作</span>
      </div>
      ${st.summary ? `<p style="font-size:13px;color:var(--ink-2);line-height:1.55">${htmlText(st.summary)}</p>` : ''}
      ${Object.keys(st.expertStyles).length ? `<label>专家方法 <select data-expert-style>${Object.entries(st.expertStyles).map(([id, label]) => `<option value="${htmlText(id)}"${id === o.expertStyle ? ' selected' : ''}>${htmlText(label)}</option>`).join('')}</select></label>` : ''}
      ${st.blueprint ? '<div data-draft-status aria-live="polite"></div><small class="blueprint-hint">展开页面可改数据、标题、正文与讲稿。未确认的修改会在刷新后丢失。</small>' : ''}
      ${st.blueprint ? '' : coverageText(job.planCoverage)}
      ${st.blueprint ? renderBlueprint(st.blueprint, st.themes, st.layouts, o.theme, st.pageTitles, st.draft) : dirsHtml + outlineHtml}
      <div class="proposal-opts" role="group" aria-label="本次制作选项">
        ${toggleItems.map(([k, lbl, on]) => {
          const unavailable = optionUnavailable(k, settings?.model || 'kimi', managed);
          return `<button type="button" class="cap-pill${unavailable && !on ? ' is-muted' : ''}" data-prop-opt="${k}" aria-pressed="${on}" aria-disabled="${Boolean(unavailable && !on)}" title="${htmlText(unavailable)}"><i class="dot-mark"></i>${lbl}</button>`;
        }).join('')}
      </div>`;
    if (Array.isArray(st.blueprint?.sections)) {
      bindDraft(card, st, () => renderProposalCard(job, settings), $('#creation-start'));
    }
    card.querySelectorAll('[data-blueprint-theme]').forEach(btn => {
      btn.onclick = () => {
        st.options.theme = btn.dataset.blueprintTheme;
        invalidateDraft(st.draft);
        renderProposalCard(job, settings);
        card.querySelector('[data-blueprint-theme][aria-pressed="true"]')?.focus();
      };
    });
    const expert = card.querySelector('[data-expert-style]');
    if (expert) expert.onchange = () => { st.options.expertStyle = expert.value; };
    card.querySelectorAll('[data-prop-dir]').forEach(btn => {
      btn.onclick = () => {
        st.selectedDirection = Number(btn.dataset.propDir);
        renderProposalCard(job, settings);
      };
    });
    card.querySelectorAll('[data-prop-opt]').forEach(btn => {
      btn.onclick = () => {
        const k = btn.dataset.propOpt;
        if (btn.getAttribute('aria-disabled') === 'true') { toast(btn.title); return; }
        invalidateDraft(st.draft);
        if (k.startsWith('img:')) {
          const id = k.slice(4);
          const set = new Set(st.options.imageUsage);
          if (set.has(id)) set.delete(id); else { set.delete('none'); set.add(id); }
          st.options.imageUsage = [...set];
        } else {
          st.options[k] = !st.options[k];
          if (k === 'narrationAudio' && st.options[k]) st.options.speakerNotes = true;
          if (k === 'speakerNotes' && !st.options[k]) st.options.narrationAudio = false;
        }
        renderProposalCard(job, settings);
      };
    });
  }
}

function collectConfirmedPayload(job){
  if (!proposalState || proposalState.jobId !== job?.id) return undefined;
  if (proposalState.kind === 'goal') {
    const v = proposalState.values;
    const pagesNum = parseInt(v.pages, 10);
    return {
      audience: v.audience.trim(),
      intent: v.intent.trim(),
      ...(job.proposal.decision ? {decision:v.decision.trim(), hypothesis:v.hypothesis.trim()}
        : {coreMessage:v.coreMessage.trim()}),
      deliveryContext: v.deliveryContext.trim(),
      knowledgeScope: v.knowledgeScope,
      canvas: v.canvas,
      ...(Number.isInteger(pagesNum) && pagesNum >= 1 && pagesNum <= 60 ? { pages: pagesNum } : {})
    };
  }
  if (proposalState.kind === 'design') {
    const dir = proposalState.blueprint ? null : proposalState.directions[proposalState.selectedDirection];
    return {
      ...(dir ? { direction: dir } : {}),
      ...(proposalState.pageTitles.size ? {pageTitles: Object.fromEntries(proposalState.pageTitles)} : {}),
      ...editPayload(proposalState.draft),
      options: { ...proposalState.options, imageUsage: [...proposalState.options.imageUsage] }
    };
  }
  return undefined;
}

const AGENT_AVATAR = '<span class="turn-avatar turn-avatar-agent" aria-hidden="true"><svg viewBox="0 0 48 48" fill="none"><path d="M4 16 27 4v8l-15 8v10l15-8v9L4 43Z" fill="#fff"/><path d="M27 4 44 13v27l-17-9v-9l9 4.8v-9.6L27 12Z" fill="#d4c7ff"/><path d="M41.5 2.5 42.6 5.4 45.5 6.5 42.6 7.6 41.5 10.5 40.4 7.6 37.5 6.5 40.4 5.4Z" fill="#fff" opacity=".92"/></svg></span>';

function renderCreation(scroll = false){
  if (!creation) return;
  const { turns, settings, job } = creation;
  // Older session snapshots lack phase and state on replies from the live stream.
  const completedMessages = [job, creation.output]
    .filter(item => item?.agentPhase === 'produce' && item.state === 'done' && item.message)
    .map(item => item.message);
  const USER_AVATAR = '<span class="turn-avatar turn-avatar-user" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none"><circle cx="12" cy="8.5" r="3.5" stroke="currentColor" stroke-width="2"/><path d="M5.5 19.5c.8-3.2 3.3-5 6.5-5s5.7 1.8 6.5 5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg></span>';
  const PHASE_TAG = { goal: '需求梳理', design: '方案规划', revise: '修订方案', produce: '成稿制作' };
  $('#creation-turns').innerHTML = turns.map(({ role, text, queued, phase, state, reviewPendingPages, materialChanges }) => {
    const isAgent = role === 'agent';
    const completed = isAgent && (phase
      ? phase === 'produce' && state === 'done'
      : completedMessages.includes(text));
    const reply = completed ? (reviewPendingPages?.length ? 'PPTX 已生成，可下载待复核稿。' : 'PPT 已完成。') : text;
    const header = isAgent
      ? `${AGENT_AVATAR}<span>PPT Studio</span><span class="turn-role-tag">${completed ? '已交付' : (PHASE_TAG[phase] || 'AI 策划师')}</span>`
      : `${queued ? '<span class="turn-role-tag queued">已排队</span>' : ''}<span>我</span>${USER_AVATAR}`;
    const files = (materialChanges?.entries || []).map(change => `<div class="material-history">${htmlText(materialSummary(change))}</div>`).join('');
    return `<div class="thread-turn ${isAgent ? 'agent-turn' : ''}"><small>${header}</small>${files}<p>${htmlText(reply)}</p></div>`;
  }).join('');
  mountResearch(creation);
  if (job?.state === 'done' && job.agentPhase === 'produce' && job.universalAuthoring?.review) {
    $('#creation-turns').insertAdjacentHTML('beforeend', reviewText(job.universalAuthoring.review));
  }
  let reply = creation.queued.length ? (creation.holdQueue
    ? '资料已更新。请核对之前排队的留言，再点击发送。' : '补充内容已排队，本轮结束后会发送。') : '';
  const canRetry = job?.actions?.includes('retry_in_conversation');
  if (job?.state === 'failed') reply = productionError(job);
  if (job?.state === 'cancelled') reply = '本次制作已停止。你可以继续讨论方案或重新制作。';
  if (creation.queued.length && ['failed','cancelled'].includes(job?.state)) reply += ' 排队留言已保留。';
  if (creationError) reply = creationError;
  $('#creation-reply').textContent = reply;
  const modelLabel = [...$('#pp-model').options].find(option => option.value === (settings.model || 'kimi'))?.textContent;
  const opts = settings.options || {};
  const tplTags = Array.isArray(settings.templateNames) && settings.templateNames.length
    ? settings.templateNames.map(t => `${t.kind === 'brand' ? '设计 Skill' : (TEMPLATE_KINDS[t.kind]?.label || '模板')} ${t.name}`)
    : (Array.isArray(settings.templates) && settings.templates.length
        ? settings.templates.map(p => `${p.includes('/brands/') ? '设计 Skill' : '模板'} ${p.split('/').pop()}`)
        : (settings.templateName ? [`${settings.template?.includes('/brands/') ? '设计 Skill' : '模板'} ${settings.templateName}`] : []));
  const optTags = [
    opts.visualStyle && opts.visualStyle !== 'auto' ? `风格 ${styleLabel(opts.visualStyle)}` : '',
    opts.narrationAudio ? '含 AI 旁白' : '',
    opts.visualReview ? '视觉巡检' : '',
    opts.animations && opts.animations !== 'fade' ? `动画 ${ANIM_LABELS[opts.animations] || opts.animations}` : ''
  ].filter(Boolean);
  const settingsText = [profileLabels[settings.profile] || profileLabels.standard, modelLabel, settings.pages ? `目标 ${settings.pages} 页` : '', CANVAS_TEXT[settings.ratio],
    ...tplTags, ...optTags,
    ...(settings.urls || []).map(u => '网页 ' + shortUrl(u)),
    ...(settings.sources || []).map(path => settings.sourceNames?.[path] || path.split('/').pop())].filter(Boolean);
  $('#creation-settings').innerHTML = settingsText.map(text => `<span>${htmlText(text)}</span>`).join('');
  renderProposalCard(job, settings);
  const start = $('#creation-start');
  const canConfirm = job?.state === 'done' && job.approvalReady;
  start.disabled = Boolean(quotaUntil(settings.model));
  start.hidden = activeCreation() || Boolean(creation.materialDraft || materialUpload) || !(canConfirm || canRetry);
  start.textContent = canRetry ? (job.agentPhase === 'produce' ? (retryLabel(job, '重新制作')) : '重试回复')
    : job?.agentPhase === 'goal' || job?.resetGoal ? '确认制作目标'
    : job?.agentPhase === 'revise' ? '确认并修改' : '确认方案并开始制作';
  start.dataset.defaultText = start.textContent;
  if (proposalState?.jobId === job?.id) syncDraftAction(proposalState, start);
  $('#creation-input').placeholder = producingCreation()
    ? '留言将在本次制作结束后交给 Agent…' : '告诉 PPT Studio 你想怎么做…';
  renderMaterialControls();
  renderConversationStatus();
  if (scroll) {
    const messages = $('#view-conversation .thread-messages');
    const last = messages.querySelector('#creation-turns > .thread-turn:last-child');
    messages.scrollTop = messages.scrollHeight;
    if (!$('#creation-live-thinking:not([hidden])') && last?.classList.contains('agent-turn') && last.offsetHeight > messages.clientHeight)
      messages.scrollTop += last.getBoundingClientRect().top - messages.getBoundingClientRect().top;
  }
  syncSidebarActive('conversation');
  renderCreationPreview();
}

function renderConversationStatus(){
  if (!creation || $('#view-conversation').hidden) return;
  const job = creation.job;
  const phase = job?.agentPhase || 'goal';
  const steps = document.querySelectorAll('.process-steps li');
  const revising = phase === 'revise' || Boolean(job?.delivery);
  const position = phase === 'produce' ? 2 : phase === 'design' || phase === 'revise' ? 1 : 0;
  const setStepLabel = (step, text) => {
    const label = step.querySelector('.process-step-label') || step;
    if (label.textContent !== text) label.textContent = text;
  };
  setStepLabel(steps[1], revising ? '修订方案' : '逐页方案');
  setStepLabel(steps[2], revising ? '修改与交付' : '制作与交付');
  steps.forEach((step,i) => {
    step.classList.toggle('past', i < position);
    step.classList.toggle('current', i === position);
    if (i === position) step.setAttribute('aria-current','step');
    else step.removeAttribute('aria-current');
  });
  let title = ({goal:'正在梳理制作目标',design:'正在拟定逐页方案',produce:revising ? '正在修改幻灯片' : '正在制作幻灯片',revise:'正在梳理修改要求'})[phase];
  const latest = latestLiveActivity(job);
  let detail = latest ? '最近动作 · ' + latest : '等待引擎返回第一条进展。';
  let busy = Boolean(job && !TERMINAL_STATES.has(job.state));
  let elapsed = '';
  if (submittingCreation || !job) {
    title = creationError ? '消息未送达' : '正在提交需求';
    detail = creationError ? '可在下方重新发送。' : '等待服务接收本轮请求。';
    busy = !creationError;
  } else if (job.state === 'done') {
    if (phase === 'produce') {
      const pending = reviewPendingText(job);
      title = pending ? 'PPTX 已生成 · 待复核' : '演示稿已完成';
      detail = pending || '可查看制作预览、下载 PPTX，或在下方继续提修改意见。';
    } else {
      title = job.approvalReady ? '等你确认' + (phase === 'goal' || job.resetGoal ? '制作目标' : revising ? '修订方案' : '逐页方案') : '等你回复';
      detail = job.approvalReady ? '阅读下方回复，可直接确认，也可以先提出修改。' : '请在下方补充需求，继续这轮对话。';
    }
  } else if (job.state === 'failed' || job.state === 'cancelled') {
    title = job.exportCheckpoint ? job.stage : job.state === 'failed' ? '本轮未完成' : '本轮已取消';
    detail = job.exportCheckpoint ? '重试将直接使用已保存的成稿。' : job.checkpointPages > 0 ? '可以从已保存的页面继续。'
      : job.actions?.includes('retry_in_conversation') ? '可以保留对话并重新制作。' : '请查看下方任务说明。';
  } else if (job.state === 'queued') {
    const queue = job.queueLane === 'planning' ? '策划队列' : '制作队列';
    title = '已进入队列'; detail = job.queuePosition ? `${queue}第 ${job.queuePosition} 位` : '等待开始处理。';
  } else if (job.state === 'stopping') {
    title = '正在停止制作'; detail = '等待引擎退出。';
  } else {
    if (phase === 'produce' && job.stage) title = job.stage.split(' · ')[0];
    const thinking = thinkingDetail(job);
    if (thinking) detail = thinking + (latest ? ' · ' + detail : '');
  }
  if (job && !submittingCreation && job.created) {
    const finished = TERMINAL_STATES.has(job.state);
    const end = finished ? (job.finishedAt || job.updated || job.created) : Date.now()/1000;
    const seconds = Math.max(0, Math.floor(end - job.created));
    elapsed = (finished ? '本轮用时 ' : '已等待 ') + Math.floor(seconds/60) + ':' + String(seconds%60).padStart(2,'0');
  }
  const panel = $('#view-conversation .process-panel');
  const awaiting = !busy && job?.state === 'done' && job.approvalReady && phase !== 'produce';
  const panelState = awaiting ? 'awaiting' : submittingCreation ? 'submitting' : job?.state || 'idle';
  if (panel.dataset.busy !== String(busy)) panel.dataset.busy = String(busy);
  if (panel.dataset.state !== panelState) panel.dataset.state = panelState;
  const settings = creation.settings;
  renderQuotaNotice($('#conversation-quota'), settings.model, settings.mode, settings.options);
  $('#creation-start').disabled = Boolean(quotaUntil(settings.model));
  const status = $('#process-title');
  if (status.textContent !== title) status.textContent = title;
  const time = $('#process-time');
  const description = $('#process-detail');
  if (time.textContent !== elapsed) time.textContent = elapsed;
  if (description.textContent !== detail) description.textContent = detail;
  renderConversationProgress(phase, submittingCreation ? null : job, busy);
}

function renderCreationPreview(){
  const job = activeCreationOutputJob();
  const running = Boolean(job && !TERMINAL_STATES.has(job.state));
  const revising = Boolean(job?.delivery);
  const open = Boolean(job && creation.drawerOpen);
  const drawer = $('#creation-drawer');
  drawer.hidden = !open;
  drawer.dataset.busy = String(running);
  $('.creation-grid').classList.toggle('drawer-open', open);
  const toggle = $('#creation-drawer-toggle');
  toggle.hidden = !job;
  toggle.textContent = open ? '收起制作' : running ? '查看制作进度' : '查看制作';
  toggle.setAttribute('aria-expanded', String(open));
  $('#creation-stop').hidden = !running;
  $('#creation-stop').disabled = !job?.actions?.includes('cancel');
  const pages = Array.isArray(job?.pages) ? job.pages : [];
  if (pages.length > previewState.creationLastPageCount && (previewState.creationPage === null || previewState.creationPage === previewState.creationLastPageCount - 1)) {
    previewState.creationPage = pages.length - 1;
  }
  previewState.creationLastPageCount = pages.length;
  if (!open) return;

  renderCreationActivity(job, pages);
  drawMilestones($('#creation-milestones'), job, pages);
  let stage = submittingCreation ? '正在提交' : '等待开始';
  if (!submittingCreation && job) {
    stage = productionHeadline(job, pages);
  }
  if ($('#creation-stage').textContent !== stage) $('#creation-stage').textContent = stage;

  const pct = productionProgressPercent(job, pages);
  const pctBadge = $('#creation-progress-pct');
  pctBadge.hidden = !job;
  pctBadge.textContent = job?.state === 'failed' ? '未完成' : job?.state === 'cancelled' ? '已取消' : `${pct}%`;
  $('#creation-progress').hidden = true;
  $('#creation-progress-track').hidden = !job;
  $('#creation-progress-bar').style.width = `${Math.max(4, pct)}%`;

  const expected = productionExpectedPages(job, pages);
  const totalSlots = Math.max(pages.length, expected);
  const knownTotal = productionKnownTotal(job, pages);
  const index = currentStageIndex(job, pages, previewState.creationPage);
  const labels = productionCompareLabels(job);
  const hasRebuilt = Boolean(pages[index]);
  const sourceUrl = productionSourceUrl(job, index);
  const canCompare = hasRebuilt && Boolean(sourceUrl);
  if (!canCompare && previewState.creationCompareMode === 'source' && hasRebuilt) previewState.creationCompareMode = 'rebuilt';
  const showSource = (!hasRebuilt && Boolean(sourceUrl) && job.state !== 'queued')
    || (canCompare && previewState.creationCompareMode === 'source');

  const pageBadge = formatStagePageBadge(index, pages, knownTotal, '制作舞台');
  $('#creation-stage-page').textContent = pageBadge;
  const chip = $('#creation-stage-chip');
  if (hasRebuilt && !showSource) {
    chip.textContent = labels.chipReady;
    chip.dataset.kind = 'ready';
  } else if (showSource && hasRebuilt) {
    chip.textContent = labels.chipSource;
    chip.dataset.kind = 'source';
  } else if (showSource && running) {
    chip.textContent = labels.chipWorking;
    chip.dataset.kind = 'working';
  } else if (running) {
    chip.textContent = '生成中';
    chip.dataset.kind = 'working';
  } else {
    chip.textContent = job?.state === 'failed' ? '未完成' : '暂无预览';
    chip.dataset.kind = '';
  }

  const compareBox = $('#creation-compare');
  compareBox.hidden = !canCompare;
  if (canCompare) {
    $('#creation-mode-rebuilt').textContent = labels.rebuilt;
    $('#creation-mode-source').textContent = labels.source;
    $('#creation-mode-rebuilt').setAttribute('aria-pressed', String(previewState.creationCompareMode !== 'source'));
    $('#creation-mode-source').setAttribute('aria-pressed', String(previewState.creationCompareMode === 'source'));
  }

  const image = $('#creation-slide');
  const liveBoard = $('#creation-live-board');
  const liveDock = $('#creation-live-dock');
  const scanOverlay = $('#creation-scan-overlay');
  const note = $('#creation-preview-note');
  const displayUrl = showSource ? sourceUrl : (hasRebuilt ? workSlideUrl(pages[index], job.previewVersions) : '');
  const fallbackText = running
    ? (revising ? '修订稿通过校验后会显示在这里。' : milestonePlaceholder(job, pages))
    : job?.state === 'failed' ? '任务还没有生成可预览的页面。'
    : '开始制作后，这里会逐页显示幻灯片。';

  if (displayUrl) {
    if (image.getAttribute('src') !== displayUrl) {
      image.dataset.failedUrl = '';
      image.classList.remove('is-revealing');
      void image.offsetWidth;
      image.src = displayUrl;
      image.classList.add('is-revealing');
    }
    const loadFailed = image.dataset.failedUrl === displayUrl;
    image.hidden = loadFailed;
    image.classList.toggle('is-source-working', !hasRebuilt && running);
    image.alt = showSource ? `第 ${index + 1} 页原稿` : `第 ${index + 1} 页预览`;
    liveBoard.hidden = !(loadFailed && running && job);
    if (loadFailed && running && job) renderStageLiveBoard(liveBoard, job, pages, { compact: true, index });
    scanOverlay.hidden = !(!hasRebuilt && running && !loadFailed);
    $('#creation-scan-text').textContent = fallbackText;
    if (hasRebuilt && running && !loadFailed) {
      renderStageLiveDock(liveDock, job, pages, index, nextIdx => {
        previewState.creationPage = nextIdx;
        renderCreationPreview();
      });
    } else {
      liveDock.hidden = true;
    }
    note.hidden = !(loadFailed && !running);
    if (loadFailed && !running) note.textContent = fallbackText;
    $('#creation-zoom').hidden = loadFailed;
  } else {
    image.hidden = true;
    image.removeAttribute('src');
    scanOverlay.hidden = true;
    liveDock.hidden = true;
    const showBoard = Boolean(running && job);
    liveBoard.hidden = !showBoard;
    if (showBoard) {
      renderStageLiveBoard(liveBoard, job, pages, { compact: true, index });
      note.hidden = true;
    } else {
      note.hidden = false;
      note.textContent = fallbackText;
    }
    $('#creation-zoom').hidden = true;
  }

  const canStep = totalSlots > 1;
  $('#creation-page-nav').hidden = !canStep;
  if (canStep) {
    $('#creation-page-count').textContent = pageBadge;
    $('#creation-prev').disabled = index <= 0;
    $('#creation-next').disabled = index >= totalSlots - 1;
  }
  previewState.creationFilmstripKey = renderFilmstrip($('#creation-filmstrip'), job, pages, index, totalSlots, running, previewState.creationFilmstripKey);

  const download = $('#creation-download');
  const pptx = job?.state === 'done' && job.artifacts?.pptx;
  $('#creation-open-work').hidden = !(pptx && job.project && pages.length);
  bindDraftCopy($('#creation-copy-draft'), job, renderBlueprint, openProduction);
  download.hidden = !pptx;
  download.textContent = reviewPendingText(job) ? '下载待复核 PPTX' : '下载 PPTX';
  if (pptx) download.href = '/api/file?path=' + encodeURIComponent(pptx);
  else download.removeAttribute('href');
  if (previewState.lightboxOwner === 'creation') renderProductionLightbox();
}

function updateCreationJob(job){
  if (!creation?.job || job.id !== creation.job.id) return;
  const previous = creation.job;
  if (job.updated && previous.updated && job.updated < previous.updated) return;
  creation.job = job;
  if (job.state === 'done' && previous.state !== 'done') {
    if (job.agentPhase === 'produce') creation.output = job;
    appendCreationReply(creation, job);
  }
  saveCreation();
  if (job.state !== previous.state) {
    renderCreation(TERMINAL_STATES.has(job.state));
    loadRecent();
  } else { updateResearch(creation); renderConversationStatus(); renderCreationPreview(); }
}

function followCreationJob(jobId){
  stopFollowingCreation();
  let stopped = false;
  let sub = null;
  stopFollowingCreation = () => {
    if (stopped) return;
    stopped = true;
    sub?.unsubscribe();
  };
  function update(job, meta = {}){
    if (stopped || creation?.job?.id !== jobId) return;
    if (meta.synthetic && meta.status === 404) {
      updateCreationJob({
        id: jobId, state: 'failed', error: { message: '任务记录已找不到，可以重新制作。' },
      });
      stopFollowingCreation();
      return;
    }
    updateCreationJob(job);
    if (TERMINAL_STATES.has(job.state)) {
      stopFollowingCreation();
      flushConversation();
    }
  }
  sub = subscribeJob(jobId, update);
}

async function sendCreation(action, text, queued = [], previous = creation?.job?.id, materialDraft = null){
  if (!creation || activeCreation()) return;
  const current = creation;
  if (quotaUntil(current.settings.model)) { renderConversationStatus(); return; }
  let refreshConversation = false;
  let accepted = false;
  if ((action === 'confirm' && ['design','revise'].includes(current.job?.agentPhase) && !current.job?.resetGoal) || (action === 'retry' && current.job?.agentPhase === 'produce')) askNotification();
  const message = action === 'message' && !queued.length && !materialDraft ? { role: 'user', text } : null;
  if (message) current.turns.push(message);
  submittingCreation = true;
  creationError = '';
  saveCreation();
  renderCreation(true);
  try {
    const confirmed = action === 'confirm' ? collectConfirmedPayload(current.job) : undefined;
    const materials = materialDraft ? {id:materialDraft.id, edits:materialDraft.edits.map(({from, to}) => ({from, to}))} : null;
    const postTurn = async (csrfRetried = false) => {
      await loadSession().catch(() => null);
      const res = await fetchWithTimeout('/api/agent-turns', {
        method: 'POST', headers: csrfHeaders({'Content-Type': 'application/json'}),
        body: JSON.stringify({ action, text, previous, model:current.settings.model, settings: current.settings,
          ...(confirmed ? { confirmed } : {}), ...(materials ? {materials} : {}) })
      }, 30000);
      const data = await res.json().catch(() => ({}));
      if (res.status === 403 && data?.error?.code === 'csrf_failed' && !csrfRetried) {
        const refreshed = await loadSession({ force: true }).catch(() => null);
        if (refreshed?.csrfToken) return postTurn(true);
      }
      return { response: res, job: data };
    };
    const { response, job } = await postTurn();
    if (handleUnauthorized(response, job)) throw new Error('登录状态已过期，正在前往登录…');
    if (response.status === 503 || response.status === 429) refreshHealth();
    if (!response.ok || !job.id) {
      if (materials && job.error?.code === 'conversation_advanced' && creation === current) {
        materialDraft.attempt = null;
        saveCreationQueue(current);
        refreshConversation = true;
      }
      throw new Error(job.error?.message || '消息发送失败。');
    }
    refreshHealth();
    loadRecent();
    if (current !== creation) return;
    if (materials) {
      if (job.materialChanges?.id !== materials.id) throw new Error('资料更新未确认，请刷新对话后重试。');
      current.turns.push({role:'user', text:job.prompt, materialChanges:job.materialChanges});
      current.settings.sources = job.sources || [];
      current.settings.sourceNames = job.sourceNames || {};
      current.materialDraft = null;
      if (materials.edits.some(edit => edit.from) && current.queued.length) current.holdQueue = true;
      materialNotice = '';
      failedMaterialUpload = null;
      proposalState = null;
    }
    if (queued.length) {
      const matchesBatch = job.prompt === text;
      if (matchesBatch) {
        for (const turn of queued) turn.queued = false;
        current.queued.splice(0, queued.length);
      }
      current.queueAttempt = null;
      saveCreationQueue(current);
      if (!matchesBatch || previous !== current.job?.id) {
        // An idempotent response can name the next turn already sent by another request.
        refreshConversation = true;
        return;
      }
    }
    if (action === 'confirm') {
      current.turns.push({ role: 'user', text: job.prompt });
      if (job.options) current.settings.options = job.options;
      if (job.ratio) current.settings.ratio = job.ratio;
      if (job.targetPages) current.settings.pages = job.targetPages;
      proposalState = null;
    }
    current.job = job;
    current.settings.model = job.model || current.settings.model;
    current.conversationId = job.conversation || current.conversationId || job.id;
    saveCreationQueue(current);
    accepted = true;
    if (job.agentPhase === 'produce') {
      current.drawerOpen = true;
      previewState.creationPage = null;
      try { localStorage.setItem('lastJob', job.id); } catch {}
      trackJob(job.id, {notifyOnFailure:true});
    }
    if (TERMINAL_STATES.has(job.state)) {
      if (job.state === 'done') {
        if (job.agentPhase === 'produce') current.output = job;
        appendCreationReply(current, job);
      }
    } else {
      followCreationJob(job.id);
    }
  } catch (error) {
    if (current === creation) {
      if (message) {
        const idx = current.turns.indexOf(message);
        if (idx >= 0) current.turns.splice(idx, 1);
        if (!$('#creation-input').value) $('#creation-input').value = text;
      }
      if (materialDraft && !$('#creation-input').value) $('#creation-input').value = text;
      creationError = error.message || '暂时连不上制作服务。';
    }
  } finally {
    if (current === creation || !creation) submittingCreation = false;
    if (current === creation) {
      saveCreation();
      renderCreation(true);
      if (refreshConversation) {
        openConversation(current.conversationId, false).catch(error => {
          if (current !== creation) return;
          creationError = error.message || '对话暂时无法刷新，补充内容已保留。';
          renderCreation();
        });
      } else if (accepted) flushConversation();
    }
  }
}

function flushCreationQueue({allowInterrupted = false} = {}){
  if (activeCreation() || !creation?.job?.id || creation.materialDraft || !creation.queued.length) return;
  if (!allowInterrupted && (creation.holdQueue || creation.job.state !== 'done')) return;
  const queued = creation.turns.filter(turn => turn.queued);
  const attempt = creation.queueAttempt;
  const batch = [];
  let length = 0;
  for (const turn of queued) {
    const size = turn.text.length + (batch.length ? 2 : 0);
    if (length + size > CREATION_MESSAGE_LIMIT || (attempt && batch.length === attempt.count)) break;
    length += size;
    batch.push(turn);
  }
  if (!batch.length) {
    creationError = '有一条已排队的留言过长，暂时无法发送。';
    renderCreation();
    return;
  }
  const previous = attempt?.previous || creation.job.id;
  creation.holdQueue = false;
  creation.queueAttempt = {previous, count: batch.length};
  saveCreationQueue(creation);
  sendCreation('message', batch.map(turn => turn.text).join('\n\n'), batch, previous);
}

async function openConversation(id, navigate = true){
  if (submittingCreation) throw new Error('正在发送消息，请稍后切换对话。');
  const request = ++conversationRequest;
  const saved = await api('/api/conversations/' + encodeURIComponent(id));
  if (request !== conversationRequest || submittingCreation) return;
  const pending = creationQueues.get(saved.id);
  let queued = [...(pending?.messages || [])];
  let queueAttempt = pending?.attempt || null;
  if (queueAttempt && queueAttempt.previous !== saved.latest.id) {
    const previous = await api('/api/jobs/' + encodeURIComponent(queueAttempt.previous)).catch(() => null);
    if (request !== conversationRequest || submittingCreation) return;
    queued = [...(creationQueues.get(saved.id)?.messages || [])];
    const next = saved.turns.find(turn => turn.role === 'user' && turn.jobId === previous?.nextTurn);
    if (next) {
      if (next.text === queued.slice(0, queueAttempt.count).join('\n\n')) queued = queued.slice(queueAttempt.count);
      queueAttempt = null;
    }
  }
  stopFollowingCreation();
  proposalState = null;
  const draft = pending?.materialDraft;
  const materialDraft = draft && !saved.turns.some(turn => turn.materialChanges?.id === draft.id) ? draft : null;
  let draftText = '';
  if (materialDraft?.wait && materialDraft.wait.jobId !== saved.latest.id) {
    draftText = materialDraft.wait.text;
    materialDraft.wait = null;
  }
  if (materialDraft?.attempt && materialDraft.attempt !== saved.latest.id) materialDraft.attempt = null;
  const turns = [...saved.turns, ...queued.map(text => ({role:'user', text, queued:true}))];
  creation = { conversationId: saved.id, turns, settings:saved.settings, job:saved.latest, output:saved.output,
    queued, queueAttempt, materialDraft, holdQueue: Boolean(pending?.hold),
    drawerOpen:saved.latest.agentPhase === 'produce' || Boolean(saved.output) };
  previewState.creationPage = null;
  creationError = '';
  resetMaterialControls();
  if (navigate || draftText) $('#creation-input').value = draftText;
  saveCreationQueue(creation);
  saveCreation();
  if (navigate) {
    if (saved.latest.agentPhase === 'produce') markRead(saved.latest.id, saved.latest.state === 'done');
    go('conversation','制作对话');
  }
  else if (!$('#view-conversation').hidden) renderCreation(true);
  if (!TERMINAL_STATES.has(saved.latest.state)) {
    if (saved.latest.agentPhase === 'produce') trackJob(saved.latest.id);
    followCreationJob(saved.latest.id);
  } else flushConversation();
}

function mountConversation(){
  mountConversationProgress(AGENT_AVATAR);
  if (creation?.queued?.length && !Object.hasOwn(creation, 'queueAttempt')) {
    creation.queueAttempt = null;
    saveCreationQueue(creation);
  }
  setInterval(() => {
    if (document.hidden) return;
    if (creation?.job) renderConversationStatus();
    if (productionJob && !$('#view-production').hidden && !TERMINAL_STATES.has(productionJob.state)) renderProduction();
    syncHomeQuota();
  }, 1000);
  setInterval(() => { if (!document.hidden) refreshHealth(); }, 30000);
  $('#creation-slide').onerror = () => {
    const img = $('#creation-slide');
    const src = img.getAttribute('src');
    if (src) img.dataset.failedUrl = src;
    img.hidden = true;
    $('#creation-scan-overlay').hidden = true;
    $('#creation-live-dock').hidden = true;
    $('#creation-zoom').hidden = true;
    const job = activeCreationOutputJob();
    if (job && !TERMINAL_STATES.has(job.state)) {
      const board = $('#creation-live-board');
      const pages = job.pages || [];
      board.hidden = false;
      renderStageLiveBoard(board, job, pages, { compact: true, index: currentStageIndex(job, pages, previewState.creationPage) });
      $('#creation-preview-note').hidden = true;
    } else if (job) {
      $('#creation-live-board').hidden = true;
      $('#creation-preview-note').hidden = false;
      $('#creation-preview-note').textContent = '这页预览暂时无法加载，可切换其他页或下载 PPTX 查看。';
    }
  };
  $('#creation-filmstrip').onclick = event => {
    const btn = event.target.closest('.film-thumb');
    if (!btn) return;
    const idx = Number(btn.dataset.slideIndex);
    if (Number.isInteger(idx)) {
      previewState.creationPage = idx;
      renderCreationPreview();
    }
  };
  $('#creation-mode-rebuilt').onclick = () => { previewState.creationCompareMode = 'rebuilt'; renderCreationPreview(); };
  $('#creation-mode-source').onclick = () => { previewState.creationCompareMode = 'source'; renderCreationPreview(); };
  $('#creation-zoom').onclick = () => {
    previewState.lightboxOwner = 'creation';
    const dialog = $('#production-lightbox');
    if (!dialog) return;
    if (!dialog.open) dialog.showModal();
    renderProductionLightbox();
  };
  $('#creation-material-add').onclick = () => openMaterialPicker();
  $('#creation-material-file').onchange = event => {
    const files = [...event.target.files];
    event.target.value = '';
    uploadConversationFiles(files, materialTarget);
    materialTarget = null;
  };
  bindFileDrop($('#creation-composer'), uploadConversationFiles);
  $('#creation-materials').onclick = event => {
    const button = event.target.closest('button');
    if (!button || button.disabled || !creation) return;
    const {materialReplace, materialRemove, materialUndo} = button.dataset;
    if (materialReplace) { openMaterialPicker(materialReplace); return; }
    const edits = creation.materialDraft?.edits || [];
    materialNotice = '';
    if (materialRemove) setMaterialEdits([...edits, {from:materialRemove, to:null}]);
    else if (materialUndo !== undefined) setMaterialEdits(edits.filter((_, index) => index !== Number(materialUndo)));
    $('#creation-material-add').focus();
  };
  $('#creation-material-retry').onclick = () => {
    if (failedMaterialUpload) uploadConversationFiles(failedMaterialUpload.files, failedMaterialUpload.target);
  };
  $('#creation-material-stop').onclick = () => {
    const input = $('#creation-input');
    const text = input.value.trim();
    if (text.length > CREATION_MESSAGE_LIMIT) { toast('每条留言最多 32000 个字符。'); return; }
    input.value = '';
    scheduleMaterialDraft(text, true);
  };
  $('#creation-material-unschedule').onclick = () => {
    const draft = creation?.materialDraft;
    if (!draft?.wait) return;
    const input = $('#creation-input');
    if (draft.wait.text) input.value = [draft.wait.text, input.value].filter(Boolean).join('\n\n');
    draft.wait = null;
    saveCreationQueue(creation);
    saveCreation();
    renderCreation();
    input.focus();
  };
  $('#creation-composer').onsubmit = event => {
    event.preventDefault();
    const input = $('#creation-input');
    const text = input.value.trim();
    if (!creation) return;
    if ($('#creation-send').disabled) return;
    if (text.length > CREATION_MESSAGE_LIMIT) { toast('每条留言最多 32000 个字符。'); return; }
    if (creation.materialDraft) {
      input.value = '';
      if (activeCreation()) scheduleMaterialDraft(text);
      else sendMaterialDraft(text);
      return;
    }
    if (!text) { flushCreationQueue({allowInterrupted:true}); return; }
    input.value = '';
    if (activeCreation() || (creation.job && creation.queued.length)) {
      creation.queued.push(text);
      creation.turns.push({ role: 'user', text, queued: true });
      saveCreationQueue(creation);
      saveCreation();
      renderCreation(true);
      flushCreationQueue({allowInterrupted:true});
    } else {
      sendCreation('message', text);
    }
  };
  $('#creation-input').onkeydown = event => {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    $('#creation-composer').requestSubmit();
  };
  $('#creation-start').onclick = () => {
    if (creation.materialDraft || materialUpload) return;
    if (creation.job?.actions?.includes('retry_in_conversation')) {
      sendCreation('retry');
      return;
    }
    if (creation.queued.length) { flushCreationQueue(); return; }
    if ($('#creation-input').value.trim()) {
      $('#creation-composer').requestSubmit();
      return;
    }
    const st = proposalState;
    if (st?.jobId === creation.job.id && st.draft?.edits.size && !st.draft.preview) {
      const current = creation;
      previewDraft(st, () => collectConfirmedPayload(current.job), finished => {
        if (current !== creation || st !== proposalState) return;
        if (!finished) return syncDraftAction(st, $('#creation-start'));
        renderProposalCard(current.job, current.settings);
        const target = $('#proposal-card').querySelector('.draft-changes,[role="alert"]');
        target?.focus({preventScroll:true});
        target?.scrollIntoView({block:'center'});
      });
      return;
    }
    sendCreation(creation.job.state === 'done' ? 'confirm' : 'retry');
  };
  $('#creation-drawer-toggle').onclick = () => showCreationDrawer(!creation.drawerOpen, !creation.drawerOpen);
  $('#creation-drawer-close').onclick = () => showCreationDrawer(false, true);
  $('#creation-drawer').onkeydown = event => {
    if (event.key === 'Escape') showCreationDrawer(false, true);
  };
  $('#creation-stop').onclick = async event => {
    if (!producingCreation()) return;
    const job = creation.job;
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await api('/api/jobs/' + encodeURIComponent(job.id) + '/cancel', 'POST');
      toast('已请求停止制作');
    } catch (error) { toast(error.message); }
    finally { button.disabled = false; }
  };
  for (const [button, delta] of [['#creation-prev', -1], ['#creation-next', 1]]) {
    $(button).onclick = () => {
      const job = activeCreationOutputJob();
      if (!job) return;
      const pages = Array.isArray(job.pages) ? job.pages : [];
      const totalSlots = Math.max(pages.length, productionExpectedPages(job, pages));
      if (totalSlots <= 1) return;
      const cur = currentStageIndex(job, pages, previewState.creationPage);
      previewState.creationPage = Math.max(0, Math.min(cur + delta, totalSlots - 1));
      renderCreationPreview();
    };
  }
  $('#creation-open-work').onclick = () => {
    const job = creation?.job?.agentPhase === 'produce' ? creation.job : creation?.output;
    if (job?.project) openCurrentWork(job.project, previewState.creationPage ?? 0).catch(error => toast(error.message));
  };
  $('#creation-download').addEventListener('click', () => {
    const job = creation?.job?.agentPhase === 'produce' ? creation.job : creation?.output;
    if (job) markRead(job.id, job.state === 'done');
  });
  observeAccountReset(resetConversationState);
}

export {
  creation,
  mountConversation,
  openConversation,
  productionError,
  renderConversationStatus,
  renderCreation,
  renderCreationPreview,
  resetConversationState,
  saveCreation,
  submittingCreation,
  welcomeCreation,
};

// Template gallery, filters, selections and specification drawer.

import { api, getSession, handleUnauthorized, observeAccountReset, observeSession } from './api.js';
import { go } from './app.js';
import { renderAttach } from './attachments.js';
import { modeRules, setMode } from './create.js';
import { S } from './state.js';
import { $, htmlText, previewUrl, toast } from './utils.js';

function dropTemplate(i){ S.templates.splice(i,1); renderAttach(); renderTemplateCombo(); if (templates.length) renderTemplates(); }

const TEMPLATE_KINDS = {
  style: { label: '内容打法', help: '决定内容怎么组织、证据怎么呈现，页型随创作需求安排。' },
  layout: { label: '页面版式', help: '先定画幅和页面结构，涵盖汇报、投影及社交图文。' },
  deck: { label: '成套方案', help: '一起沿用品牌视觉和页型，适合反复做同一类汇报。' },
  brand: { label: '设计 Skill', help: '选一套设计规则，让 AI 按它的配色、字体和表达方式制作整份演示。' }
};

const CANVAS_TEXT = {
  ppt169: '16:9', ppt43: '4:3', story: '9:16', xiaohongshu: '3:4',
  moments: '1:1', wechat: '2.35:1', banner: '16:9 横幅', a4: 'A4'
};

const HIDDEN_BUILTIN_DECKS = new Set(['中国电信', '中汽研']);

let templates = [];

let templateRequest;

let templateLoadSeq = 0;

let templateKind = 'all';

let activeDrawerTemplate = null;

let renderedSessionKey = 'local';

const drawer = $('#drawer');

function isEnterpriseSession(session = getSession()){
  return Boolean(session?.authMode && session.authMode !== 'local');
}

function sessionRenderKey(session = getSession()){
  if (!isEnterpriseSession(session)) return 'local';
  return `${session.authMode}|${session.userid || ''}|${session.isAdmin ? '1' : '0'}`;
}

const COMBO_SLOTS = [
  { kind: 'style',  title: '① 内容打法', role: '定论证与结构', empty: '自由组织逻辑' },
  { kind: 'layout', title: '② 页面版式', role: '定画幅与骨架', empty: '默认 16:9 自动' },
  { kind: 'brand',  title: '③ 设计 Skill', role: '定品牌配色', empty: '跟随视觉风格' },
  { kind: 'deck',   title: '或 成套方案', role: '骨架+视觉一体', empty: '按需套固定母版' },
];

function templateRatioOwner(){
  if (modeRules.get(S.mode)?.acceptsTemplate === false) return null;
  const preferred = S.templates.find(t => t.kind === 'layout') || S.templates.find(t => t.kind === 'deck');
  if (preferred && Object.hasOwn(CANVAS_TEXT, preferred.canvas)) {
    return preferred;
  }
  return null;
}

function templateRatio(){
  return templateRatioOwner()?.canvas || null;
}

function isTemplateSelected(template){
  return S.templates.some(t => t.path === template.path);
}

function selectTemplate(template){
  if (!template) return false;
  if (isTemplateSelected(template)) return false;
  S.templates = S.templates.filter(t => t.kind !== template.kind);
  S.templates.push(template);
  renderAttach();
  renderTemplateCombo();
  if (templates.length) renderTemplates();
  return true;
}

function toggleTemplate(template){
  const idx = S.templates.findIndex(t => t.path === template.path);
  if (idx >= 0) {
    S.templates.splice(idx, 1);
    renderAttach(); renderTemplateCombo(); renderTemplates();
    return false;
  }
  S.templates = S.templates.filter(t => t.kind !== template.kind);
  S.templates.push(template);
  renderAttach(); renderTemplateCombo(); renderTemplates();
  return true;
}

function setTemplateKind(kind){
  if (!kind || (kind !== 'all' && !Object.hasOwn(TEMPLATE_KINDS, kind))) return;
  templateKind = kind;
  $('#template-filters')?.querySelectorAll('button').forEach(filter =>
    filter.setAttribute('aria-pressed', String(filter.dataset.kind === kind)));
  if (templates.length) renderTemplates();
}

function renderTemplateCombo(){
  const bar = $('#template-combo');
  if (!bar) return;
  bar.hidden = false;
  const count = S.templates.length;
  bar.classList.toggle('has-selection', count > 0);
  const slots = COMBO_SLOTS.map(slot => {
    const idx = S.templates.findIndex(t => t.kind === slot.kind);
    const picked = idx >= 0 ? S.templates[idx] : null;
    const filled = Boolean(picked);
    const valueText = filled ? templateTitle(picked) : slot.empty;
    const actionAttr = filled
      ? `data-open-slot="${idx}" title="查看 ${htmlText(valueText)} 详情"`
      : `data-focus-kind="${slot.kind}" title="筛选${slot.title}"`;
    return `<div class="combo-slot${filled ? ' is-filled' : ''}">
      <button type="button" class="combo-slot-main" ${actionAttr}>
        <span class="combo-slot-kind"><span>${htmlText(slot.title)}</span><em>${htmlText(slot.role)}</em></span>
        <span class="combo-slot-value">${htmlText(valueText)}</span>
      </button>
      ${filled ? `<button type="button" class="combo-slot-remove" aria-label="移除${htmlText(TEMPLATE_KINDS[slot.kind]?.label || '模板')}" data-remove-template="${idx}">✕</button>` : ''}
    </div>`;
  }).join('');
  const layoutPicked = S.templates.find(t => t.kind === 'layout');
  const deckPicked = S.templates.find(t => t.kind === 'deck');
  const note = layoutPicked && deckPicked
    ? `<p class="combo-note">已同时选页面版式与成套方案：将沿用「${htmlText(templateTitle(deckPicked))}」品牌视觉，页型骨架以「${htmlText(templateTitle(layoutPicked))}」为准。</p>`
    : '';
  const actions = count
    ? `<div class="combo-actions">
        <button type="button" class="btn" id="combo-clear">清空</button>
        <button type="button" class="btn primary" id="combo-go">带这 ${count} 项去创作</button>
      </div>`
    : `<span class="combo-empty-hint">留空也可以，日常 16:9 汇报直接创作最快</span>`;
  bar.innerHTML = `
    <div class="combo-head">
      <div class="combo-title-wrap">
        <strong>${count ? `已选模板组合（${count} / 4）` : '拼装你的模板组合'}</strong>
        <span class="combo-sub">每类最多 1 项，跨类可叠加；点下方空槽可直达对应分类</span>
      </div>
      ${actions}
    </div>
    <div class="combo-slots">${slots}</div>
    ${note}`;
  const clearBtn = bar.querySelector('#combo-clear');
  if (clearBtn) {
    clearBtn.onclick = () => {
      S.templates = [];
      renderAttach(); renderTemplateCombo(); if (templates.length) renderTemplates();
    };
  }
  const goBtn = bar.querySelector('#combo-go');
  if (goBtn) {
    goBtn.onclick = () => {
      if (modeRules.get(S.mode)?.acceptsTemplate === false) setMode('dialog');
      go('home', '创作台');
      $('#prompt').focus();
      toast(`已带入 ${S.templates.length} 项模板组合`);
    };
  }
}

function templateSpecs(template){
  return [CANVAS_TEXT[template.canvas] || template.canvas, template.pages ? `${template.pages} 种页型` : ''].filter(Boolean);
}

function templateColor(template){
  return /^#[0-9a-f]{6}$/i.test(template.color) ? template.color : '';
}

function templateTitle(template){
  return template.kind === 'brand' ? template.nameZh.replace(/\s*·\s*品牌视觉$/, '') : template.nameZh;
}

function templateCard(template){
  const skill = template.kind === 'brand';
  const specs = templateSpecs(template);
  const cover = !skill && template.cover;
  const selected = isTemplateSelected(template);
  const accent = skill ? templateColor(template) : '';
  const visual = cover ? `<span class="cov"><img src="${previewUrl(cover)}" alt="" loading="lazy"></span>` : '';
  const enterprise = isEnterpriseSession();
  const local = template.source === 'local'
    ? `<span class="local-template">${enterprise ? (template.visibility === 'private' ? '仅自己可见' : '企业共享') : '本地提取'}</span>`
    : (enterprise && template.visibility === 'private' ? '<span class="local-template">仅管理员可见</span>' : '');
  const badge = selected ? '<span class="selected-badge">已选</span>' : '';
  const cls = ['tcard', cover ? '' : 'text-entry', selected ? 'is-selected' : '', accent ? 'brand-accent' : ''].filter(Boolean).join(' ');
  const styleAttr = accent ? ` style="--accent:${accent}"` : '';
  return `<button type="button" class="${cls}"${styleAttr} data-template="${htmlText(template.path)}">
    ${badge}${visual}
    <span class="bd">
      <span class="nm">${htmlText(templateTitle(template))}</span>
      <span class="ds">${htmlText((skill && template.guideZh) || template.descZh)}</span>
      ${template.useCase ? `<span class="uc">${htmlText(template.useCase)}</span>` : ''}
      ${specs.length && !skill ? `<span class="meta">${specs.map(htmlText).join(' / ')}</span>` : ''}
      ${local}
    </span>
  </button>`;
}

function renderTemplateFilters(){
  const options = [['all', '全部', templates.length], ...Object.entries(TEMPLATE_KINDS).map(([kind, info]) =>
    [kind, info.label, templates.filter(template => template.kind === kind).length])];
  $('#template-filters').innerHTML = options.map(([kind, label, count]) =>
    `<button type="button" class="template-filter" data-kind="${kind}" aria-pressed="${templateKind === kind}">${label}<span>${count}</span></button>`).join('');
}

function renderTemplates(){
  renderTemplateCombo();
  const terms = $('#template-search').value.normalize('NFKC').trim().toLowerCase().split(/\s+/).filter(Boolean);
  const results = templates.filter(template => {
    if (templateKind !== 'all' && templateKind !== template.kind) return false;
    const fields = [template.id, template.nameZh, template.descZh, template.useCase, template.guideZh,
      TEMPLATE_KINDS[template.kind]?.label, CANVAS_TEXT[template.canvas], ...(template.previews || []).map(page => page.name)];
    const content = fields.join(' ').normalize('NFKC').toLowerCase();
    return terms.every(term => content.includes(term));
  });
  $('#template-status').textContent = `显示 ${results.length} / ${templates.length} 项模板`;
  if (!results.length) {
    $('#tgrid').innerHTML = '<p class="empty">没有找到匹配的模板。可换个关键词，或切换到「全部」。</p>';
    return;
  }
  $('#tgrid').innerHTML = Object.entries(TEMPLATE_KINDS).map(([kind, info]) => {
    const items = results.filter(template => template.kind === kind).sort((a,b) => (b.source === 'local') - (a.source === 'local'));
    if (!items.length) return '';
    const compact = kind === 'style' || kind === 'brand';
    return `<section class="template-group">
      <h3>${info.label}</h3><p>${info.help}</p>
      <div class="template-grid${compact ? ' compact' : ''}">${items.map(templateCard).join('')}</div>
    </section>`;
  }).join('');
}

async function loadTemplates(){
  if (templateRequest) { await templateRequest; return; }
  if (templates.length) { renderTemplates(); return; }
  $('#template-status').textContent = '正在加载模板…';
  const seq = ++templateLoadSeq;
  const req = (async () => {
  try {
    const response = await fetch('/api/templates', { cache: 'no-store' });
    if (response.status === 401) {
      handleUnauthorized(response, await response.json().catch(() => ({})));
      return;
    }
    if (!response.ok) throw new Error('Template request failed');
    const { items } = await response.json();
    if (!Array.isArray(items)) throw new Error('Invalid template response');
    if (seq !== templateLoadSeq) return;
    templates = items.filter(template => template.kind !== 'deck' || template.source !== 'builtin'
      || !HIDDEN_BUILTIN_DECKS.has(template.id));
    renderedSessionKey = sessionRenderKey();
    renderTemplateFilters();
    renderTemplates();
  } catch {
    if (seq !== templateLoadSeq) return;
    $('#template-status').textContent = '模板暂时加载失败。';
    $('#tgrid').innerHTML = '<button type="button" class="btn template-retry">重新加载</button>';
  } finally {
    if (templateRequest === req) templateRequest = null;
  }
  })();
  templateRequest = req;
  return req;
}

// 规范里的表格与段落以纯文本渲染，本地提取的内容同样经过转义。
function specDocument(source){
  const body = source.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, '').trim();
  return body.split(/\n\s*\n/).map(block => {
    const lines = block.trim().split(/\r?\n/);
    if (lines.length > 1 && lines[0].startsWith('|') && /^\|[\s:|-]+\|$/.test(lines[1])) {
      const rows = [lines[0], ...lines.slice(2)];
      return '<div class="spec-table"><table>' + rows.map((line, i) => {
        const tag = i ? 'td' : 'th';
        return '<tr>' + line.replace(/^\||\|$/g, '').split('|').map(cell =>
          `<${tag}>${htmlText(cell.trim().replace(/`/g,''))}</${tag}>`).join('') + '</tr>';
      }).join('') + '</table></div>';
    }
    if (lines.length === 1 && /^#{1,6} /.test(block)) return '<h4>' + htmlText(block.replace(/^#+ /,'')) + '</h4>';
    return '<p>' + htmlText(block.replace(/^> /gm, '').replace(/^- /gm, '• ')) + '</p>';
  }).join('');
}

function openDrawer(template){
  activeDrawerTemplate = template;
  const skill = template.kind === 'brand';
  const color = ['deck', 'brand'].includes(template.kind) && templateColor(template);
  const previews = template.previews || [];
  const first = !skill && previews[0];
  const specs = templateSpecs(template).map(spec => `<span>${htmlText(spec)}</span>`).join('');
  const enterprise = isEnterpriseSession();
  const canToggleVis = enterprise && template.canManage;
  const nextVis = template.visibility === 'private' ? 'public' : 'private';
  const visLabel = template.visibility === 'private' ? '设为全公司共享' : '转为私有';
  drawer.innerHTML = `
    <div class="dh">
      <div><p class="kind">${htmlText(TEMPLATE_KINDS[template.kind]?.label || '模板')}</p>
        <h3 id="template-title">${htmlText(templateTitle(template))}</h3></div>
      <button type="button" class="x" aria-label="关闭模板详情" autofocus>×</button>
    </div>
    <div class="db">
      <p class="dintro">${htmlText(template.descZh)}</p>
      ${template.useCase ? `<section class="dsec"><h4>适用场景</h4><p>${htmlText(template.useCase)}</p></section>` : ''}
      ${template.guideZh ? `<section class="dsec"><h4>${skill ? '设计规则' : '怎么用'}</h4><p>${htmlText(template.guideZh)}</p></section>` : ''}
      <div class="facts">
        ${specs}
        ${color ? `<span><span class="swatch" style="background:${color}"></span> 主色 ${color}</span>` : ''}
        <span title="检查模板工作区能否通过校验并安装到项目">${template.installVerified ? '已通过套用检查' : '套用检查待确认'}</span>
        ${enterprise ? `<span>${template.visibility === 'private' ? '仅自己可见' : '全公司共享'}</span>` : ''}
      </div>
      ${first ? `<section class="dsec">
        <h4>页型预览</h4>
        <div class="dpreview" data-canvas="${htmlText(template.canvas)}"><img src="${previewUrl(first.path)}" alt="${htmlText(first.name)}示例"></div>
        <div class="page-choices" role="group" aria-label="切换页型">
          ${previews.map((page, index) => `<button type="button" class="btn" data-page="${index}" aria-pressed="${index === 0}">${htmlText(page.name)}</button>`).join('')}
        </div>
      </section>` : ''}
      ${skill ? '<details class="skill-spec"><summary>查看完整设计规范（原文）</summary><div class="skill-source" aria-live="polite"></div></details>' : ''}
    </div>
    <div class="df">
      ${canToggleVis ? `<button class="btn" type="button" id="drawer-toggle-visibility">${visLabel}</button>` : ''}
      <button class="btn" type="button" id="drawer-toggle-combo">${isTemplateSelected(template) ? '从组合移除' : (S.templates.some(t => t.kind === template.kind) ? '替换同类模板' : '加入模板组合')}</button>
      <button class="btn primary" type="button" id="drawer-use-now">立即去创作</button>
    </div>`;
  if (skill) {
    const details = drawer.querySelector('.skill-spec');
    const content = details.querySelector('.skill-source');
    let loading = false;
    details.ontoggle = async () => {
      if (!details.open || loading || details.dataset.loaded) return;
      loading = true;
      content.textContent = '正在读取规范…';
      try {
        const response = await fetch('/api/design-spec?id=' + encodeURIComponent(template.id));
        if (!response.ok) throw new Error();
        content.innerHTML = specDocument((await response.json()).source);
        details.dataset.loaded = 'true';
      } catch {
        content.textContent = '规范暂时无法读取，请收起后重试。';
      } finally { loading = false; }
    };
  }
  drawer.querySelector('.x').onclick = () => drawer.close();
  drawer.querySelector('#drawer-toggle-visibility')?.addEventListener('click', async event => {
    const btn = event.currentTarget;
    btn.disabled = true;
    try {
      await api('/api/admin/templates/' + encodeURIComponent(template.id) + '/visibility', 'POST', { visibility: nextVis });
      template.visibility = nextVis;
      invalidateTemplates();
      drawer.close();
      await loadTemplates();
      toast(nextVis === 'public' ? '已设为全公司共享模板' : '已转为私有模板');
    } catch (error) {
      btn.disabled = false;
      toast(error.message || '修改模板可见性失败。');
    }
  });
  drawer.querySelector('#drawer-toggle-combo').onclick = () => {
    const added = toggleTemplate(template);
    drawer.close();
    toast(added ? `已加入模板组合：${templateTitle(template)}（共 ${S.templates.length} 项）` : `已移出组合：${templateTitle(template)}`);
  };
  drawer.querySelector('#drawer-use-now').onclick = () => {
    if (!isTemplateSelected(template)) toggleTemplate(template);
    if (modeRules.get(S.mode)?.acceptsTemplate === false) setMode('dialog');
    renderAttach();
    drawer.close();
    go('home', '创作台');
    $('#prompt').focus();
    toast((skill ? '已选设计 Skill：' : '已选模板：') + templateTitle(template));
  };
  if (first) {
    const choices = drawer.querySelector('.page-choices');
    const image = drawer.querySelector('.dpreview img');
    choices.onclick = event => {
      const button = event.target.closest('[data-page]');
      if (!button) return;
      const page = previews[Number(button.dataset.page)];
      image.src = previewUrl(page.path);
      image.alt = page.name + '示例';
      choices.querySelectorAll('button').forEach(choice => choice.setAttribute('aria-pressed', choice === button));
    };
  }
  if (!drawer.open) drawer.showModal();
}

function invalidateTemplates(){
  templateLoadSeq += 1;
  templateRequest = null;
  templates = [];
}

function findTemplate(paths = []){
  return templates.find(item => paths.includes(item.path));
}

function findTemplateById(kind, id){
  return templates.find(item => item.kind === kind && item.id === id) || null;
}

function mountTemplates(){
  renderTemplateCombo();
  $('#template-combo').addEventListener('click', event => {
    const button = event.target.closest('[data-remove-template]');
    if (button) { dropTemplate(Number(button.dataset.removeTemplate)); return; }
    const focusSlot = event.target.closest('[data-focus-kind]');
    if (focusSlot) { setTemplateKind(focusSlot.dataset.focusKind); return; }
    const openSlot = event.target.closest('[data-open-slot]');
    if (openSlot) {
      const tpl = S.templates[Number(openSlot.dataset.openSlot)];
      if (tpl) openDrawer(tpl);
    }
  });
  $('#template-filters').addEventListener('click', event => {
    const button = event.target.closest('[data-kind]');
    if (!button || templateKind === button.dataset.kind) return;
    templateKind = button.dataset.kind;
    $('#template-filters').querySelectorAll('button').forEach(filter =>
      filter.setAttribute('aria-pressed', filter === button));
    renderTemplates();
  });
  $('#template-search').addEventListener('input', () => {
    if (templates.length) renderTemplates();
  });
  $('#tgrid').addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    if (button.classList.contains('template-retry')) { loadTemplates(); return; }
    const template = templates.find(item => item.path === button.dataset.template);
    if (template) openDrawer(template);
  });
  drawer.addEventListener('close', () => { activeDrawerTemplate = null; });
  drawer.addEventListener('click', event => {
    if (event.target !== drawer) return;
    const box = drawer.getBoundingClientRect();
    if (event.clientX < box.left) drawer.close();
  });
  observeSession(session => {
    const nextKey = sessionRenderKey(session);
    if (nextKey === renderedSessionKey) return;
    renderedSessionKey = nextKey;
    if (templates.length) {
      renderTemplates();
      if (drawer.open && activeDrawerTemplate) {
        const latest = templates.find(item => item.path === activeDrawerTemplate.path);
        if (latest) openDrawer(latest);
      }
    }
  });
  observeAccountReset(({ reason } = {}) => {
    invalidateTemplates();
    activeDrawerTemplate = null;
    if (drawer.open) drawer.close();
    renderTemplateCombo();
    if (reason === 'switch' && !$('#view-templates')?.hidden) loadTemplates();
  });
}

export {
  CANVAS_TEXT,
  TEMPLATE_KINDS,
  dropTemplate,
  findTemplate,
  findTemplateById,
  invalidateTemplates,
  loadTemplates,
  mountTemplates,
  openDrawer,
  renderTemplates,
  selectTemplate,
  templateRatio,
  templateRatioOwner,
  templateTitle,
};

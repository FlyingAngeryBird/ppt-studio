// Unconfirmed content stays in this view. The server derives changes from its own plan.
import { api } from './api.js';
import { mountComparison } from './draft-compare.js';
import { htmlText as esc } from './utils.js';

export function createDraft(review, coverage) {
  return { review, coverage, active: new Set(), edits: new Map(), linkText: true, version: 0, preview: null, busy: false, error: '' };
}

function pageName(n) {
  return n ? `第 ${Number(n)} 页` : '整稿';
}

export function reviewText(report, canJump = false, hasCoverageGaps = false) {
  if (!report) return '';
  if (report.unavailable) return '<small class="draft-note">本次未完成文字复核，请对照原始资料检查。</small>';
  const mode = { spoken: '现场讲述', reading: '会前阅读', auto: '通用' }[report.mode] || '通用';
  const line = `${mode} · ${Number(report.sections)} 章 ${Number(report.pages)} 页 · ${Number(report.dataPages)} 个数据页`;
  const items = report.items || [];
  if (!items.length) return `<div class="draft-note">${line}${hasCoverageGaps ? '' : ' · 未发现规则可识别的冲突'}</div>`;
  return `<details class="draft-review">
    <summary>${line}<strong>${Number(report.count)} 处待核对</strong></summary>
    <ul>${items.map(item => `<li>${canJump && item.page
      ? `<button type="button" data-jump="${Number(item.page)}">${pageName(item.page)}</button>`
      : `<b>${pageName(item.page)}</b>`} ${esc(item.message)}</li>`).join('')}</ul>
    <small>${report.count > items.length ? '仅显示前 30 处。' : ''}提示由规则生成，请以原材料为准。</small>
  </details>`;
}

export function coverageText(report, canJump = false) {
  if (!report?.count) return '';
  const items = report.items.slice(0, 3);
  return `<details class="draft-review">
    <summary>本次要求<strong>${Number(report.count)} 项待核对</strong></summary>
    <ul>${items.map(item => `<li><b>${esc(item.kind)}</b> · ${item.status === 'missing' ? '正文未见明确答案' : '请核对正文是否回答'}
      ${item.sourceFound ? '，已有对应资料' : ''} ${item.pages.map(page => canJump
        ? `<button type="button" data-jump="${Number(page)}">${pageName(page)}</button>`
        : pageName(page)).join(' ')}</li>`).join('')}</ul>
    <small>${report.count > items.length ? '其余要求可展开引用资料查看。' : '可展开引用资料查看原要求。'}</small>
  </details>`;
}

function field(n, key, label, value, draft, { max = 130, rows = 2, cell = false } = {}) {
  const id = `${Number(n)}:${key}`;
  const saved = draft.edits.get(id)?.value ?? value ?? '';
  const attrs = `aria-label="${esc(pageName(n) + ' ' + label)}" data-draft-field="${id}" data-original="${esc(value ?? '')}"`;
  if (cell) return `<input ${attrs} value="${esc(saved)}" maxlength="${max}"${key.startsWith('chart.') ? ' inputmode="decimal"' : ''}>`;
  return `<label>${esc(label)}<textarea ${attrs} rows="${rows}" maxlength="${max}">${esc(saved)}</textarea></label>`;
}

function grid(slide, draft) {
  const { chart, table, metrics, page } = slide;
  let headings, body;
  if (chart) {
    headings = ['分类', ...chart.series.map(s => s.name)];
    body = chart.categories.map((name, i) => [esc(name), ...chart.series.map((s, j) =>
      field(page, `chart.${j}.${i}`, `${name} ${s.name}`, s.values[i], draft, { cell: true, max: 32 }))]);
  } else if (table) {
    headings = table.columns;
    body = table.rows.map((row, i) => row.map((value, j) =>
      field(page, `table.${i}.${j}`, `第 ${i + 1} 行 ${headings[j]}`, value, draft, { cell: true, max: 54 })));
  } else if (metrics) {
    headings = ['指标', '数值'];
    body = metrics.map((item, i) => ['label', 'value'].map((key, j) =>
      field(page, `metrics.${i}.${key}`, `第 ${i + 1} 项${headings[j]}`, item[key], draft, { cell: true, max: j ? 14 : 50 })));
  } else return '';
  return `<div class="blueprint-data" role="region" tabindex="0" aria-label="编辑第${Number(page)}页数据">
    <table><thead><tr>${headings.map(h => `<th scope="col">${esc(h)}</th>`).join('')}</tr></thead>
    <tbody>${body.map(row => `<tr>${row.map(c => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}

export function draftSection(section, draft) {
  const n = section?.slides?.[0]?.page;
  const heading = `<h3>${esc(section?.title || '')}</h3><p>${esc(section?.question || '')}</p>`;
  if (!draft || !Number.isInteger(n) || n < 1) return heading;
  if (!draft.active.has('section-' + n)) {
    return `${heading}<button class="draft-link" type="button" data-section-open="${n}">编辑章节</button>`;
  }
  return `<div class="draft-fields">
    <button class="draft-link" type="button" data-section-reset="${n}">还原本章标题与问题</button>
    ${field(n, 'section.title', '章节名', section.title, draft, {max:45, rows:1})}
    ${field(n, 'section.question', '章节问题', section.question, draft)}
    <small>章节名同步到本章页眉。若封面包含目录，目录也会更新。</small>
  </div>`;
}

export function draftPage(slide, draft, display) {
  if (!draft) return display;
  const n = Number(slide.page);
  if (!draft.active.has(n)) {
    const label = slide.chart || slide.metrics || slide.table ? '编辑数据与正文' : '编辑正文与讲稿';
    return `<button type="button" class="draft-link" data-draft-open="${n}">${label}</button>${display}`;
  }
  const edit = (key, label, value, options) => field(n, key, label, value, draft, options);
  return `<div class="draft-fields">
    <button type="button" class="draft-link" data-draft-reset="${n}">还原本页数据与正文</button>
    ${grid(slide, draft)}
    ${slide.hero ? edit('hero', '焦点', slide.hero, { max: 24, rows: 1 }) : ''}
    ${edit('lead', '导语', slide.lead)}
    ${slide.blocks.map((block, i) => `<fieldset><legend>论据 ${i + 1}</legend>
      ${edit(`blocks.${i}.heading`, '小标题', block.heading, { max: 55, rows: 1 })}
      ${edit(`blocks.${i}.body`, '正文', block.body, { max: 260, rows: 3 })}
      ${edit(`blocks.${i}.anchor`, '数据或案例', block.anchor, { max: 65 })}
      ${block.evidence?.length ? `<small>来源 ${block.evidence.map(item => esc(item.id)).join(' · ')}</small>` : ''}
    </fieldset>`).join('')}
    ${slide.takeaway ? edit('takeaway', '决策启示', slide.takeaway) : ''}
    ${edit('notes', '讲稿补充', slide.notes, { max: 2200, rows: 4 })}
  </div>`;
}

export function draftThesis(text, draft) {
  if (!draft) return `<p class="blueprint-thesis">${esc(text)}</p>`;
  const active = draft.active.has(0);
  return `<div class="draft-fields">${active ? field(0, 'thesis', '整稿主张', text, draft, { max: 220 })
    : `<p class="blueprint-thesis">${esc(text)}</p>`}
    <button type="button" class="draft-link" data-draft-${active ? 'reset' : 'open'}="0">${active ? '还原' : '编辑'}整稿主张</button>
  </div>`;
}

export function editPayload(draft) {
  if (!draft?.edits.size) return {};
  const chartEdits = [], textEdits = [];
  for (const {page, key, value} of draft.edits.values()) {
    if (key.startsWith('chart.')) {
      const [, series, index] = key.split('.');
      const numeric = Number(value);
      if (!/^[+\-]?(?:\d+\.?\d*|\.\d+)(?:e[+\-]?\d+)?$/i.test(value) || !Number.isFinite(numeric) ||
          (Number.isInteger(numeric) && !Number.isSafeInteger(numeric))) {
        throw new Error(`${pageName(page)}的图表需填入有效数字，请保留原单位。`);
      }
      chartEdits.push({page, series: Number(series), index: Number(index), value: numeric});
    } else {
      textEdits.push({page, field: key, value});
    }
  }
  return {
    ...(chartEdits.length ? {chartEdits, linkText: draft.linkText} : {}),
    ...(textEdits.length ? {textEdits} : {}),
    ...(draft.preview ? {reviewToken: draft.preview.reviewToken} : {})
  };
}

export function invalidateDraft(draft) {
  if (!draft) return;
  draft.version++;
  draft.busy = false;
  draft.preview = null;
  draft.error = '';
}

function changedText(change) {
  const left = Array.from(String(change.before ?? ''));
  const right = Array.from(String(change.after ?? ''));
  const limit = Math.min(left.length, right.length);
  let head = 0, tail = 0;
  while (head < limit && left[head] === right[head]) head++;
  while (tail < limit - head && left.at(-tail - 1) === right.at(-tail - 1)) tail++;
  // Highlight the entire number and unit, including identical leading and trailing digits.
  const digit = ch => /[０-９0-9.,，]/.test(ch || '');
  while (head && digit(left[head - 1])) head--;
  while (tail && /[０-９0-9.%％]/.test(left.at(-tail))) tail--;
  const part = value => esc(value.slice(head, value.length - tail).join('') || '空');
  return `${esc(left.slice(0, head).join(''))}<del>${part(left)}</del><span aria-hidden="true"> → </span><ins>${part(right)}</ins>${esc(left.slice(left.length - tail).join(''))}`;
}

function reportChanges(result) {
  if (!result) return '';
  return `<div class="draft-changes" tabindex="-1" aria-label="修改预览">
    <strong>请核对 ${result.changes.length} 处变化</strong>
    <div class="draft-pair${result.layoutPreview?.pages.length ? ' has-drawing' : ''}">
      <div class="draft-comparison" aria-label="页面对照" role="region"></div>
      <ol tabindex="0" aria-label="改动清单">${result.changes.map(change => `<li>
        <b>${pageName(change.page)} · ${esc(change.label)}${change.linked ? ' · 联动' : ''}</b>
        <div>${changedText(change)}</div>
      </li>`).join('')}</ol>
    </div>
    ${result.residuals?.length ? `<p>仍出现原值，请核对 ${result.residuals.map(r => pageName(r.page) + esc(r.label)).join('、')}。</p>` : ''}
    ${reviewText(result.review, true, Boolean(result.planCoverage?.count))}
    ${coverageText(result.planCoverage, true)}
    <div class="draft-tools">
      <button type="button" class="btn primary" data-accept-preview>按此预览制作</button>
      <small>下方保留输入原文，继续编辑会重新预览。</small>
    </div></div>`;
}

export function syncDraftAction(st, start) {
  const d = st?.draft;
  if (!d || start.hidden) return;
  const base = start.dataset.defaultText;
  if (st.copyUrl) {
    start.disabled = d.busy || !(d.edits.size || st.pageTitles.size);
    start.textContent = d.busy ? '正在检查…' : d.preview ? '确认另存修订版' : base;
    return;
  }
  if (base) start.textContent = !d.edits.size ? base : d.busy ? '正在检查…' : d.preview ? '确认修改并制作' : '预览修改';
  start.setAttribute('aria-busy', String(d.busy));
}

export function bindDraft(card, st, redraw, start) {
  const originals = new Map(st.blueprint.sections.flatMap(s => (s.slides || []).map(p => [p.page, p.title])));
  card.querySelectorAll('[data-page-title]').forEach(input => {
    const page = Number(input.dataset.pageTitle);
    const original = originals.get(page);
    const restore = input.parentElement.querySelector('[data-restore-title]');
    const heading = input.closest('details').querySelector('summary strong');
    input.oninput = () => {
      const value = input.value.trim();
      if (value === original) st.pageTitles.delete(page);
      else st.pageTitles.set(page, value);
      restore.disabled = !st.pageTitles.has(page);
      heading.textContent = value || '请填写标题';
    };
    restore.onclick = () => { input.value = original; input.dispatchEvent(new Event('input')); input.focus(); };
  });
  const d = st.draft;
  const status = card.querySelector('[data-draft-status]');
  function update() {
    const hasData = [...d.edits.values()].some(item => item.key.startsWith('chart.'));
    const count = d.edits.size + st.pageTitles.size;
    status.innerHTML = `${d.preview ? '' : reviewText(d.review, true, Boolean(d.coverage?.count)) + coverageText(d.coverage, true)}
      ${d.edits.size ? `<div class="draft-tools">
        <b>已修改 ${count} 项</b>
        ${hasData ? `<label><input type="checkbox" data-link-text ${d.linkText ? 'checked' : ''}> 同步可核对的文字</label>` : ''}
        <button type="button" class="draft-link" data-undo-all>撤销全部修改</button>
      </div>` : ''}
      ${d.error ? `<p role="alert">${esc(d.error)}</p>` : ''}
      ${reportChanges(d.preview)}`;
    mountComparison(status.querySelector('.draft-comparison'), d.preview);
    const link = status.querySelector('[data-link-text]');
    const accept = status.querySelector('[data-accept-preview]');
    if (accept) accept.onclick = () => { if (!start.hidden && !start.disabled) start.click(); };
    if (link) link.onchange = () => { d.linkText = link.checked; invalidateDraft(d); update(); status.querySelector('[data-link-text]')?.focus(); };
    const undo = status.querySelector('[data-undo-all]');
    if (undo) undo.onclick = () => {
      invalidateDraft(d);
      d.edits.clear();
      d.active.clear();
      d.linkText = true;
      st.pageTitles.clear();
      redraw();
      card.querySelector('[data-draft-open]')?.focus();
    };
    status.querySelectorAll('[data-jump]').forEach(btn => {
      btn.onclick = () => {
        const title = card.querySelector(`[data-page-title="${Number(btn.dataset.jump)}"]`);
        if (title) { title.closest('details').open = true; title.focus(); }
      };
    });
    syncDraftAction(st, start);
  }
  card.querySelectorAll('[data-draft-open],[data-draft-reset],[data-section-open],[data-section-reset]').forEach(btn => {
    btn.onclick = () => {
      const section = btn.hasAttribute('data-section-open') || btn.hasAttribute('data-section-reset');
      const key = section ? 'section' : 'draft';
      const reset = btn.hasAttribute(`data-${key}-reset`);
      const n = Number(btn.getAttribute(`data-${key}-${reset ? 'reset' : 'open'}`));
      const scope = section ? 'section-' + n : n;
      if (reset) {
        for (const [id, entry] of d.edits) {
          if (entry.page === n && entry.key.startsWith('section.') === section) d.edits.delete(id);
        }
        d.active.delete(scope);
        invalidateDraft(d);
      } else d.active.add(scope);
      redraw();
      const dest = card.querySelector(`[data-${key}-${reset ? 'open' : 'reset'}="${n}"]`);
      if (dest?.closest('details')) dest.closest('details').open = true;
      dest?.focus();
    };
  });
  card.querySelectorAll('[data-page-title],[data-draft-field]').forEach(input => {
    input.addEventListener('input', () => {
      const id = input.dataset.draftField;
      if (id) {
        const [page, key] = id.split(':');
        const value = input.value.trim();
        if (value === input.dataset.original) d.edits.delete(id);
        else d.edits.set(id, {page: Number(page), key, value});
      }
      invalidateDraft(d);
      update();
    });
  });
  update();
}

export async function previewDraft(st, payload, refresh) {
  const d = st.draft;
  if (d.busy) return;
  const version = ++d.version;
  d.error = '';
  d.busy = true;
  refresh(false);
  try {
    const target = st.copyUrl ? {action:'preview'} : {previous:st.jobId};
    const confirmed = payload();
    const request = previewPage => api(st.copyUrl || '/api/blueprint-preview', 'POST',
      {...target, confirmed, previewPage}, {timeoutMs: 30000});
    const result = await request(0);
    if (version !== d.version) return;
    result.loadDrawing = async n => {
      const next = await request(n);
      if (version !== d.version || next.reviewToken !== result.reviewToken) throw new Error('stale');
      return next.layoutPreview;
    };
    d.preview = result;
  } catch (err) {
    if (version === d.version) d.error = err.message || '未能核对改动，请重试。';
  } finally {
    if (version === d.version) { d.busy = false; refresh(true); }
  }
}

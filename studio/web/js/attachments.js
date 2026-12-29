// Upload and URL attachments, source preview and attachment tags.

import { api, csrfHeaders, fetchWithTimeout, handleUnauthorized, loadSession, observeAccountReset } from './api.js';
import {
  clearVisualStyle,
  modeAllowsOptions, modeAllowsUrls, modeRules, refreshHealth, styleLabel,
  syncParamsBadge, syncStarterSuggestion,
} from './create.js';
import { S } from './state.js';
import { CANVAS_TEXT, TEMPLATE_KINDS, dropTemplate, templateRatio, templateRatioOwner, templateTitle } from './templates.js';
import { $, htmlText, toast } from './utils.js';
import { openWorkPreview } from './works.js';

function addUrl(){
  const input = $('#url-input');
  const raw = input.value.trim();
  if (!raw) return;
  if (!/^https?:\/\/\S+$/i.test(raw)) {
    toast('请输入以 http:// 或 https:// 开头的完整链接');
    input.focus();
    return;
  }
  if (S.urls.length >= 10) { toast('最多添加 10 条网页链接'); return; }
  if (!S.urls.includes(raw)) S.urls.push(raw);
  input.value = '';
  renderAttach();
  toast('已添加网页来源');
}

/* 上传资料（点击 + 拖放复用同一条链路） */
const sourceNames = {};

let uploadsPending = false;

const sourcePreviews = new Map();

let sourcePreviewPath = null;

function uploadPreviewUrl(path, page){
  return '/api/uploads/preview' + (page ? '/' + page : '') + '?path=' + encodeURIComponent(path);
}

function renderSourcePreview(){
  const panel = $('#source-preview');
  const path = sourcePreviewPath;
  const preview = sourcePreviews.get(path);
  panel.hidden = !preview;
  panel.closest('.home-inner').classList.toggle('source-open', Boolean(preview));
  document.querySelectorAll('[data-source-preview]').forEach(button => {
    button.setAttribute('aria-expanded', String(S.sources[Number(button.dataset.sourcePreview)] === path));
  });
  const image = $('#source-preview-slide');
  const thumbs = $('#source-preview-thumbs');
  const status = $('#source-preview-status');
  if (!preview) {
    image.removeAttribute('src');
    thumbs.replaceChildren();
    delete thumbs.dataset.path;
    return;
  }
  const isImage = Boolean(preview.imageUrl);
  const ready = Boolean(preview.pageCount) && !preview.error;
  const visible = ready && (!isImage || preview.loaded);
  const name = $('#source-preview-name');
  $('#source-preview-title').textContent = isImage ? '图片预览' : '原稿预览';
  name.textContent = preview.name;
  name.title = preview.name;
  status.hidden = visible;
  status.textContent = preview.error || (isImage ? '正在加载图片…' : '正在准备逐页预览…');
  image.hidden = !visible;
  $('#source-preview-controls').hidden = !visible;
  $('#source-preview-retry').hidden = !preview.error;
  const previous = $('#source-preview-prev');
  const next = $('#source-preview-next');
  const count = $('#source-preview-count');
  previous.hidden = next.hidden = count.hidden = isImage;
  thumbs.hidden = isImage || !ready || preview.pageCount < 2;
  if (isImage || !ready) {
    thumbs.replaceChildren();
    delete thumbs.dataset.path;
  }
  if (!ready) {
    image.removeAttribute('src');
    return;
  }
  const number = preview.index + 1;
  const url = preview.imageUrl || uploadPreviewUrl(path, number);
  if (image.getAttribute('src') !== url) image.src = url;
  image.alt = isImage ? preview.name : `原稿第 ${number} 页幻灯片`;
  if (isImage) return;
  count.textContent = `${number} / ${preview.pageCount}`;
  previous.disabled = number <= 1;
  next.disabled = number >= preview.pageCount;
  if (thumbs.dataset.path !== path) {
    thumbs.dataset.path = path;
    thumbs.innerHTML = Array.from({length:preview.pageCount}, (_, index) =>
      `<button class="work-preview-thumb" type="button" data-source-page="${index}" aria-label="查看原稿第 ${index + 1} 页">
        <img src="${uploadPreviewUrl(path, index + 1)}" alt="" loading="lazy"><span aria-hidden="true">${index + 1}</span>
      </button>`).join('');
  }
  thumbs.querySelector('[aria-current]')?.removeAttribute('aria-current');
  const selected = thumbs.children[preview.index];
  if (selected) {
    selected.setAttribute('aria-current', 'page');
    const left = selected.offsetLeft - 3;
    const right = left + selected.offsetWidth + 6;
    if (left < thumbs.scrollLeft) thumbs.scrollLeft = left;
    else if (right > thumbs.scrollLeft + thumbs.clientWidth) thumbs.scrollLeft = right - thumbs.clientWidth;
  }
}

async function openSourcePreview(path, retry = false){
  const existing = sourcePreviews.get(path);
  if (!S.sources.includes(path) || (!existing?.imageUrl && !/\.pptx$/i.test(path))) return;
  sourcePreviewPath = path;
  if (existing && (!retry || existing.imageUrl)) {
    if (retry) delete existing.error;
    renderSourcePreview();
    return;
  }
  const preview = {name:sourceNames[path] || path.split('/').pop(), index:0};
  sourcePreviews.set(path, preview);
  renderSourcePreview();
  try {
    const data = await api(uploadPreviewUrl(path));
    if (!Number.isInteger(data.pageCount) || data.pageCount < 1) throw new Error('这份原稿没有可预览的幻灯片。');
    preview.pageCount = data.pageCount;
  } catch (error) {
    preview.error = error.message || '暂时无法读取预览。';
  }
  if (sourcePreviewPath === path && sourcePreviews.get(path) === preview) renderSourcePreview();
}

function closeSourcePreview(returnFocus = false){
  const index = S.sources.indexOf(sourcePreviewPath);
  sourcePreviewPath = null;
  renderSourcePreview();
  if (returnFocus) document.querySelector(`[data-source-preview="${index}"]`)?.focus();
}

function showSourceSlide(index){
  const preview = sourcePreviews.get(sourcePreviewPath);
  if (!preview?.pageCount || preview.imageUrl) return;
  preview.index = Math.min(Math.max(index, 0), preview.pageCount - 1);
  renderSourcePreview();
}

function stepSourceSlide(direction){
  showSourceSlide((sourcePreviews.get(sourcePreviewPath)?.index || 0) + direction);
}

async function uploadOneFile(f, csrfRetried = false){
  const r = await fetchWithTimeout('/api/uploads?name=' + encodeURIComponent(f.name), {
    method: 'POST', headers: csrfHeaders({'Content-Type': 'application/octet-stream'}), body: f
  }, 120000);
  const d = await r.json().catch(() => ({}));
  if (r.status === 403 && d?.error?.code === 'csrf_failed' && !csrfRetried) {
    const refreshed = await loadSession({ force: true }).catch(() => null);
    if (refreshed?.csrfToken) return uploadOneFile(f, true);
  }
  return { r, d };
}

function bindFileDrop(surface, receiveFiles){
  let dragDepth = 0;
  surface.addEventListener('dragenter', event => {
    if (!event.dataTransfer?.types?.includes('Files')) return;
    event.preventDefault();
    dragDepth++;
    surface.classList.add('is-dragover');
  });
  surface.addEventListener('dragover', event => {
    if (event.dataTransfer?.types?.includes('Files')) event.preventDefault();
  });
  surface.addEventListener('dragleave', () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) surface.classList.remove('is-dragover');
  });
  surface.addEventListener('drop', event => {
    dragDepth = 0;
    surface.classList.remove('is-dragover');
    const files = [...(event.dataTransfer?.files || [])];
    if (!files.length) return;
    event.preventDefault();
    receiveFiles(files);
  });
}

async function uploadFiles(files){
  if (!files.length || uploadsPending) return;
  uploadsPending = true;
  try {
    await loadSession().catch(() => null);
    for (const f of files) {
      toast('上传中：' + f.name);
      const { r, d } = await uploadOneFile(f);
      if (handleUnauthorized(r, d)) { toast('登录状态已过期，正在前往登录…'); break; }
      if (!r.ok) {
        if (r.status === 503) refreshHealth();
        toast(d.error?.message || '上传失败：' + f.name);
        continue;
      }
      sourceNames[d.path] = d.name;
      if (/\.(png|jpe?g|webp|bmp|gif)$/i.test(d.path)) {
        sourcePreviews.set(d.path, {name:d.name, index:0, pageCount:1, imageUrl:URL.createObjectURL(f)});
      }
      S.sources.push(d.path);
      renderAttach();
      if (['edit', 'beautify'].includes(S.mode) && /\.pptx$/i.test(d.path)) openSourcePreview(d.path);
      toast('已附加：' + d.name);
    }
  } catch (error) { toast(error?.message || '上传连接中断，请重试。'); }
  finally { uploadsPending = false; renderAttach(); }
}

function shortUrl(url){
  try {
    const u = new URL(url);
    const path = u.pathname === '/' ? '' : u.pathname;
    const text = u.hostname + path;
    return text.length > 34 ? text.slice(0, 32) + '…' : text;
  } catch { return url.slice(0, 34); }
}

function renderSelectionGuide(activeTemplates, hasVisualStyle){
  const box = $('#selection-guide');
  if (!box) return;
  if (!modeAllowsOptions(S.mode) || (!activeTemplates.length && !hasVisualStyle)) {
    box.hidden = true;
    box.replaceChildren();
    return;
  }
  const rows = [];
  if (!activeTemplates.length && hasVisualStyle) {
    const ratio = S.ratio || 'ppt169';
    const ratioName = CANVAS_TEXT[ratio] || ratio;
    const isUniversal = ['dialog', 'doc'].includes(S.mode) && ratio === 'ppt169' && S.options.authoring !== 'freeform' && S.options.animations !== 'custom';
    const summary = isUniversal
      ? `将走<strong>默认 16:9 快速引擎</strong>，按「<strong>${htmlText(styleLabel(S.options.visualStyle))}</strong>」视觉风格自动排版。`
      : `将按「<strong>${htmlText(styleLabel(S.options.visualStyle))}</strong>」视觉风格${['dialog', 'doc'].includes(S.mode) ? `与 <strong>${htmlText(ratioName)}</strong> 画幅` : ''}进行定制排版。`;
    rows.push(`<div class="selection-guide-row"><span class="selection-guide-dot" aria-hidden="true"></span><span class="selection-guide-text">${summary}</span></div>`);
  } else {
    const layoutTpl = activeTemplates.find(t => t.kind === 'layout');
    const styleTpl = activeTemplates.find(t => t.kind === 'style');
    const brandTpl = activeTemplates.find(t => t.kind === 'brand');
    const deckTpl = activeTemplates.find(t => t.kind === 'deck');
    const parts = [];
    if (layoutTpl) {
      const ratioLabel = CANVAS_TEXT[layoutTpl.canvas] || layoutTpl.canvas;
      const pagesNote = layoutTpl.pages ? ` · ${layoutTpl.pages} 种页型` : '';
      parts.push(`骨架与画幅锁定为「<strong>${htmlText(templateTitle(layoutTpl))}</strong>」（${htmlText(ratioLabel)}${htmlText(pagesNote)}）`);
    } else if (deckTpl) {
      const ratioLabel = CANVAS_TEXT[deckTpl.canvas] || deckTpl.canvas;
      parts.push(`套用成套方案「<strong>${htmlText(templateTitle(deckTpl))}</strong>」（${htmlText(ratioLabel)}）的母版与视觉`);
    } else {
      parts.push('画幅与页面骨架自由排版');
    }
    if (styleTpl) {
      parts.push(`论证按「<strong>${htmlText(templateTitle(styleTpl))}</strong>」打法组织`);
    }
    if (brandTpl) {
      parts.push(`配色由「<strong>${htmlText(templateTitle(brandTpl))}</strong>」设计 Skill 主导`);
    } else if (hasVisualStyle && !deckTpl) {
      parts.push(`配色参考「<strong>${htmlText(styleLabel(S.options.visualStyle))}</strong>」视觉风格`);
    }
    rows.push(`<div class="selection-guide-row"><span class="selection-guide-dot" aria-hidden="true"></span><span class="selection-guide-text">已切入<strong>模板定制模式</strong>：${parts.join('；')}。</span></div>`);
    if (layoutTpl && deckTpl) {
      rows.push(`<div class="selection-guide-row"><span class="selection-guide-dot" aria-hidden="true"></span><span class="selection-guide-text">叠加规则：同时选了页面版式与成套方案时，将沿用「${htmlText(templateTitle(deckTpl))}」视觉并换用「${htmlText(templateTitle(layoutTpl))}」页型骨架。</span></div>`);
    }
    if (hasVisualStyle && (brandTpl || deckTpl)) {
      const winner = brandTpl ? `设计 Skill · ${templateTitle(brandTpl)}` : `成套方案 · ${templateTitle(deckTpl)}`;
      rows.push(`<div class="selection-guide-warn">
        <span>「${htmlText(winner)}」会优先主导品牌配色，建议移除视觉风格以免规则冲突。</span>
        <button type="button" class="guide-inline-btn" data-guide-action="clear-style">移除视觉风格</button>
      </div>`);
    }
  }
  box.innerHTML = rows.join('');
  box.hidden = false;
}

function renderAttach(){
  const box = $('#attachments');
  const items = [];
  const rule = modeRules.get(S.mode);
  const hasVisualStyle = Boolean(modeAllowsOptions(S.mode) && S.options.visualStyle && S.options.visualStyle !== 'auto');
  if (hasVisualStyle) {
    items.push(`<span class="atag">🎨 风格 <b>${htmlText(styleLabel(S.options.visualStyle))}</b><button type="button" aria-label="移除视觉风格" data-remove-attachment="style">✕</button></span>`);
  }
  const activeTemplates = rule?.acceptsTemplate === false ? [] : S.templates;
  const tplChip = $('#chip-templates');
  if (tplChip) {
    tplChip.classList.toggle('has-value', activeTemplates.length > 0);
    $('#chip-templates-label').textContent = activeTemplates.length ? `模板 · ${activeTemplates.length}` : '选模板';
  }
  activeTemplates.forEach((tpl, idx) => {
    const kindTag = TEMPLATE_KINDS[tpl.kind]?.label || '模板';
    items.push(`<span class="atag">${htmlText(kindTag)} <b>${htmlText(templateTitle(tpl))}</b><button type="button" aria-label="移除模板" data-remove-attachment="template" data-attachment-index="${idx}">✕</button></span>`);
  });
  if (modeAllowsUrls(S.mode)) {
    S.urls.forEach((u, i) => {
      items.push(`<span class="atag" title="${htmlText(u)}">🔗 <b>${htmlText(shortUrl(u))}</b><button type="button" aria-label="移除链接" data-remove-attachment="url" data-attachment-index="${i}">✕</button></span>`);
    });
  }
  S.sources.forEach((p, i) => {
    const filename = htmlText(sourceNames[p] || p.split('/').pop());
    const remove = `<button type="button" aria-label="移除文件" data-remove-attachment="source" data-attachment-index="${i}">✕</button>`;
    if (/\.pptx$/i.test(p) || sourcePreviews.get(p)?.imageUrl) {
      items.push(`<span class="atag source-attachment"><button type="button" class="source-attachment-open" data-source-preview="${i}"
        title="${filename}" aria-label="预览 ${filename}" aria-controls="source-preview" aria-expanded="${sourcePreviewPath === p}">
        📎 <b>${filename}</b><small>预览</small></button>${remove}</span>`);
    } else items.push(`<span class="atag">📎 <b>${filename}</b>${remove}</span>`);
  });
  box.innerHTML = items.length ? `<div class="atags">${items.join('')}</div>` : '';
  renderSelectionGuide(activeTemplates, hasVisualStyle);
  $('#pp-pages').disabled = S.mode === 'beautify' || S.mode === 'image' || S.mode === 'extract';
  const ratioOwner = templateRatioOwner();
  const fixedRatio = templateRatio();
  $('#pp-ratio').value = fixedRatio || S.ratio;
  $('#pp-ratio').disabled = Boolean(fixedRatio || rule?.sourceLayout);
  const ratioLock = $('#pp-ratio-lock');
  if (ratioLock) {
    if (ratioOwner && fixedRatio) {
      ratioLock.textContent = `已由「${templateTitle(ratioOwner)}」锁定`;
      ratioLock.hidden = false;
    } else if (rule?.sourceLayout) {
      ratioLock.textContent = '沿用原稿画幅';
      ratioLock.hidden = false;
    } else {
      ratioLock.hidden = true;
    }
  }
  const authoringLock = $('#pp-authoring-lock');
  if (authoringLock) {
    const templateActive = activeTemplates.length > 0 && modeAllowsUrls(S.mode);
    authoringLock.textContent = templateActive ? '已选模板，自动走模板定制流程' : '';
    authoringLock.hidden = !templateActive;
  }
  syncParamsBadge();
  syncStarterSuggestion();
}

function dropSource(i){
  const [path] = S.sources.splice(i,1);
  if (sourcePreviewPath === path) closeSourcePreview();
  const preview = sourcePreviews.get(path);
  if (preview?.imageUrl) URL.revokeObjectURL(preview.imageUrl);
  sourcePreviews.delete(path);
  renderAttach();
}

function dropUrl(i){ S.urls.splice(i,1); renderAttach(); }

function mountAttachments(){
  /* 网页链接输入 */
  $('#chip-url').onclick = event => {
    const bar = $('#url-bar');
    bar.hidden = !bar.hidden;
    event.currentTarget.setAttribute('aria-expanded', String(!bar.hidden));
    if (!bar.hidden) $('#url-input').focus();
  };
  $('#url-add').onclick = addUrl;
  $('#url-input').onkeydown = event => {
    if (event.key === 'Enter') { event.preventDefault(); addUrl(); }
  };
  $('#source-preview-close').onclick = () => closeSourcePreview(true);
  $('#source-preview-retry').onclick = () => openSourcePreview(sourcePreviewPath, true);
  $('#source-preview-prev').onclick = () => stepSourceSlide(-1);
  $('#source-preview-next').onclick = () => stepSourceSlide(1);
  $('#source-preview-thumbs').onclick = event => {
    const button = event.target.closest('[data-source-page]');
    if (button) showSourceSlide(Number(button.dataset.sourcePage));
  };
  $('#source-preview').addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.preventDefault(); closeSourcePreview(true); }
    if (!sourcePreviews.get(sourcePreviewPath)?.imageUrl && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
      event.preventDefault();
      stepSourceSlide(event.key === 'ArrowLeft' ? -1 : 1);
    }
  });
  $('#source-preview-slide').onload = event => {
    const preview = sourcePreviews.get(sourcePreviewPath);
    if (preview?.imageUrl && preview.imageUrl === event.currentTarget.getAttribute('src')) {
      preview.loaded = true;
      renderSourcePreview();
    }
  };
  $('#source-preview-slide').onerror = event => {
    const preview = sourcePreviews.get(sourcePreviewPath);
    if (!preview?.pageCount || !event.currentTarget.getAttribute('src')) return;
    if (preview.imageUrl) {
      preview.loaded = false;
      preview.error = '这张图片暂时无法显示。可以重试，或重新上传图片。';
      renderSourcePreview();
      return;
    }
    event.currentTarget.hidden = true;
    const status = $('#source-preview-status');
    status.hidden = false;
    status.textContent = '这一页暂时无法显示，可以切换页面或重试。';
    $('#source-preview-retry').hidden = false;
  };
  $('#source-preview-enlarge').onclick = () => {
    const path = sourcePreviewPath;
    const preview = sourcePreviews.get(path);
    if (!preview?.pageCount) return;
    if (preview.imageUrl) {
      openWorkPreview(preview.name, [preview.imageUrl], null, 0, null, {
        imageLabel:preview.name, slideUrl:url => url
      });
      return;
    }
    const pages = Array.from({length:preview.pageCount}, (_, index) => index + 1);
    openWorkPreview(preview.name, pages, null, preview.index, null, {
      slideUrl: number => uploadPreviewUrl(path, number),
      onPageChange: index => { if (sourcePreviewPath === path) showSourceSlide(index); }
    });
  };
  $('#attachments').addEventListener('click', event => {
    const remove = event.target.closest('[data-remove-attachment]');
    if (remove) {
      const index = Number(remove.dataset.attachmentIndex);
      switch (remove.dataset.removeAttachment) {
        case 'source': dropSource(index); break;
        case 'url': dropUrl(index); break;
        case 'template': dropTemplate(index); break;
        case 'style': clearVisualStyle(); break;
      }
      return;
    }
    const button = event.target.closest('[data-source-preview]');
    if (!button) return;
    const path = S.sources[Number(button.dataset.sourcePreview)];
    if (sourcePreviewPath === path) closeSourcePreview();
    else {
      openSourcePreview(path);
      $('#source-preview').scrollIntoView({block:'nearest'});
    }
  });
  $('#selection-guide')?.addEventListener('click', event => {
    const btn = event.target.closest('[data-guide-action="clear-style"]');
    if (!btn) return;
    clearVisualStyle();
    toast('已移除视觉风格，将由所选模板主导配色');
  });
  $('#chip-upload').onclick = () => { if (!uploadsPending) $('#file').click(); };
  $('#file').onchange = async (e) => {
    const files = [...e.target.files];
    e.target.value = '';
    await uploadFiles(files);
  };
  bindFileDrop($('#composer'), uploadFiles);
  observeAccountReset(() => {
    for (const preview of sourcePreviews.values()) {
      if (preview?.imageUrl) {
        try { URL.revokeObjectURL(preview.imageUrl); } catch {}
      }
    }
    sourcePreviews.clear();
    for (const k of Object.keys(sourceNames)) delete sourceNames[k];
    sourcePreviewPath = null;
    uploadsPending = false;
    renderSourcePreview();
  });
}

export {
  mountAttachments,
  bindFileDrop,
  renderAttach,
  shortUrl,
  sourceNames,
  sourcePreviews,
  uploadPreviewUrl,
  uploadOneFile,
  uploadsPending,
};

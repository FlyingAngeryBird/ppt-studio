// Work library, slide previews, notes and downloads.

import { api, observeAccountReset } from './api.js';
import { openVisualEditor } from './visual-editor.js';
import { closeWorkRefinement, openProjectWork, syncWorkTools } from './editor.js';
import { subscribeJob } from './sse.js';
import { TERMINAL_STATES } from './state.js';
import { markRead, trackJob } from './tasks.js';
import { $, htmlText, jobError, reviewPendingText, timeText, toast } from './utils.js';

const workViewer = $('#work-preview');

const workImage = $('#work-preview-image');

const workThumbs = $('#work-preview-thumbs');

let workPreview = null;

function workSlideUrl(path, versions){
  const version = versions?.[path];
  return '/api/slide-preview?path=' + encodeURIComponent(path) + (version ? '&v=' + encodeURIComponent(version) : '');
}

function workDownloadUrl(path){
  return '/api/file?path=' + encodeURIComponent(path);
}

function updateWorkDownload(pptx, exportsList = [], pending = false){
  const download = $('#work-preview-download');
  const menuWrap = $('#work-preview-exports');
  const menuBody = $('#work-preview-export-menu');
  const validExports = Array.isArray(exportsList) ? exportsList.filter(e => e?.path) : [];
  download.textContent = pending ? '下载待复核 PPTX' : '下载 PPTX';
  if (validExports.length > 1) {
    download.hidden = true;
    download.removeAttribute('href');
    menuWrap.hidden = false;
    menuWrap.open = false;
    menuBody.innerHTML = validExports.map(e =>
      `<a class="btn" href="${workDownloadUrl(e.path)}" title="${htmlText(e.name)}"><span>${htmlText(e.label || 'PPTX')}</span><small>${htmlText(e.name)}</small></a>`
    ).join('');
  } else {
    menuWrap.hidden = true;
    menuWrap.open = false;
    menuBody.replaceChildren();
    const target = validExports[0]?.path || pptx;
    download.hidden = !target;
    if (target) download.href = workDownloadUrl(target);
    else download.removeAttribute('href');
  }
}

function renderWorkSlideNotes(){
  const box = $('#work-preview-notes');
  const btn = $('#work-preview-notes-toggle');
  if (!workPreview || !workPreview.notesOpen) {
    box.hidden = true;
    btn.setAttribute('aria-pressed', 'false');
    return;
  }
  btn.setAttribute('aria-pressed', 'true');
  box.hidden = false;
  if (workPreview.notesLoading) {
    box.innerHTML = '<h4>演讲备注</h4>正在加载备注…';
    return;
  }
  const items = workPreview.notesData?.items || [];
  const cur = items[workPreview.index];
  const text = cur?.text || workPreview.notesData?.total || '本页暂无演讲备注。';
  box.innerHTML = `<h4>第 ${workPreview.index + 1} 页 · 演讲备注</h4>${htmlText(text)}`;
}

async function toggleWorkNotes(){
  const preview = workPreview;
  if (!preview || (!preview.notesData && !preview.projectId)) return;
  preview.notesOpen = !preview.notesOpen;
  if (preview.notesOpen && !preview.notesData && !preview.notesLoading) {
    preview.notesLoading = true;
    renderWorkSlideNotes();
    try {
      preview.notesData = await api('/api/projects/' + encodeURIComponent(preview.projectId) + '/notes');
    } catch {
      preview.notesData = { items: [], total: '备注加载失败。' };
    } finally {
      preview.notesLoading = false;
    }
  }
  if (workPreview === preview) renderWorkSlideNotes();
}

function drawWorkThumbs(){
  workThumbs.innerHTML = workPreview.pages.map((path, index) =>
    `<button class="work-preview-thumb" type="button" data-work-page="${index}" aria-label="查看第 ${index + 1} 页">
      <img src="${workPreview.slideUrl(path)}" alt="" loading="lazy"><span aria-hidden="true">${String(index + 1).padStart(2,'0')}</span>
    </button>`).join('');
}

function showWorkSlide(index){
  if (!workPreview) return;
  const total = workPreview.pages.length;
  const next = Math.max(0, Math.min(index, total - 1));
  if (next !== workPreview.index) closeWorkRefinement();
  workPreview.index = next;
  const page = workPreview.index;
  const src = workPreview.slideUrl(workPreview.pages[page]);
  if (workImage.getAttribute('src') !== src) {
    $('#work-preview-error').hidden = true;
    workImage.hidden = false;
    workImage.src = src;
  }
  workImage.alt = workPreview.imageLabel || `第 ${page + 1} 页幻灯片`;
  $('#work-preview-count').textContent = `${page + 1} / ${total}`;
  $('#work-preview-prev').disabled = page === 0;
  $('#work-preview-next').disabled = page === total - 1;
  workThumbs.querySelector('[aria-current]')?.removeAttribute('aria-current');
  const selected = workThumbs.children[page];
  if (selected) {
    selected.setAttribute('aria-current', 'page');
    const left = selected.offsetLeft - 3;
    const right = left + selected.offsetWidth + 6;
    if (left < workThumbs.scrollLeft) workThumbs.scrollLeft = left;
    else if (right > workThumbs.scrollLeft + workThumbs.clientWidth) workThumbs.scrollLeft = right - workThumbs.clientWidth;
  }
  renderWorkSlideNotes();
  workPreview.onPageChange?.(page);
}

function openWorkPreview(title, pages, pptx, index = 0, jobId = null, meta = {}){
  if (!pages.length) return;
  workPreview = {
    pages, index, jobId, versions: meta.versions,
    imageLabel: meta.imageLabel,
    slideUrl:meta.slideUrl || (path => workSlideUrl(path, workPreview.versions)),
    onPageChange:meta.onPageChange,
    projectId: meta.projectId || null, pptx, model:meta.model, visualReview:meta.visualReview,
    busy:false,
    exports: meta.exports || [],
    notesCount: meta.notesCount || 0,
    notesOpen: false,
    notesLoading: false,
    notesData: meta.notes || null
  };
  const pending = reviewPendingText(meta);
  $('#work-preview-title').textContent = pending ? `${title} · 待复核` : title;
  $('#work-preview-notes-toggle').hidden = !(workPreview.notesData?.hasNotes || (workPreview.projectId && workPreview.notesCount > 0));
  $('#work-preview-notes-toggle').setAttribute('aria-pressed', 'false');
  $('#work-preview-notes').hidden = true;
  updateWorkDownload(pptx, workPreview.exports, Boolean(pending));
  const isImage = Boolean(meta.imageLabel);
  $('#work-preview-controls').hidden = isImage;
  workThumbs.hidden = isImage;
  $('#work-preview-error').textContent = isImage ? '这张图片暂时无法显示。' : '这页暂时无法加载，可以切换查看其他页。';
  if (isImage) workThumbs.replaceChildren();
  else drawWorkThumbs();
  workThumbs.scrollLeft = 0;
  if (!workViewer.open) workViewer.showModal();
  closeWorkRefinement();
  syncWorkTools();
  showWorkSlide(index);
}

function updateLiveWorkPreview(job, pages){
  if (!workViewer.open || workPreview?.jobId !== job.id) return;
  updateWorkDownload(job.artifacts?.pptx, [], Boolean(reviewPendingText(job)));
  if (!pages.length) return;
  workPreview.versions = job.previewVersions;
  if (pages.length === workPreview.pages.length && pages.every((path, index) => path === workPreview.pages[index])) {
    refreshWorkImages(workThumbs, pages, workPreview.versions);
    const source = workSlideUrl(pages[workPreview.index], workPreview.versions);
    if (workImage.getAttribute('src') !== source) showWorkSlide(workPreview.index);
    return;
  }
  const path = workPreview.pages[workPreview.index];
  const previousIndex = pages.indexOf(path);
  workPreview.pages = pages;
  drawWorkThumbs();
  showWorkSlide(previousIndex < 0 ? workPreview.index : previousIndex);
}

function refreshWorkImages(container, pages, versions){
  container.querySelectorAll('img').forEach((image, index) => {
    const source = workSlideUrl(pages[index], versions);
    if (image.getAttribute('src') !== source) image.src = source;
  });
}

/* 作品 + 实时面板 */
let liveSubscription = null;

let works = [];

let worksLoaded = false;

let worksRequest = 0;

let workLiveJob = null;

async function loadWorks(){
  const request = ++worksRequest;
  try {
    const [pd, ad] = await Promise.all([
      api('/api/projects'),
      fetch('/api/jobs?active=1').then(r => r.json()).catch(() => ({items:[]}))
    ]);
    let job = ad.items?.[0];
    const live = Boolean(job);
    if (!job) {
      let lastId = '';
      try { lastId = localStorage.getItem('lastJob') || ''; } catch {}
      if (lastId) {
        const r = await fetch('/api/jobs/' + encodeURIComponent(lastId)).catch(() => null);
        if (r?.ok) job = await r.json().catch(() => null);
        else if (r && (r.status === 403 || r.status === 404)) {
          try { localStorage.removeItem('lastJob'); } catch {}
        }
      }
    }
    if (request !== worksRequest || $('#view-works').hidden) return;
    works = Array.isArray(pd.items) ? pd.items : [];
    worksLoaded = true;
    renderWorks();
    renderLive(job, live);
  } catch (error) {
    if (request !== worksRequest || $('#view-works').hidden) return;
    $('#work-count').textContent = location.protocol === 'file:'
      ? '请通过本地服务打开 PPT Studio，才能读取作品。'
      : '暂时无法刷新作品，请重试。';
    if (location.protocol === 'file:') {
      $('#wlist').innerHTML = '<div class="empty"><a class="btn primary" href="http://127.0.0.1:7900/#works">打开 PPT Studio</a></div>';
    } else if (!worksLoaded) {
      $('#wlist').innerHTML = '<div class="empty"><button type="button" class="btn" id="work-retry">重新加载</button></div>';
      $('#work-retry').onclick = loadWorks;
    } else {
      toast(error.message || '作品加载失败，请重试。');
    }
  }
}

function renderWorks(){
  if (!worksLoaded) return;
  const query = $('#work-search').value.trim().toLowerCase();
  const matched = works.map((project, index) => ({project, index}))
    .filter(({project}) => String(project?.title || '').toLowerCase().includes(query));
  $('#work-count').textContent = query ? `${matched.length} 项搜索结果` : `共 ${works.length} 件作品`;
  $('#wlist').innerHTML = matched.length ? matched.map(({project: p, index}) => {
    const title = htmlText(p.title);
    return `
      <article class="work-card">
        <div class="work-cover">${p.cover ? `<img src="${workSlideUrl(p.cover)}" alt="" loading="lazy">` : '暂无封面'}</div>
        <div class="work-info">
          <h3 class="work-title" title="${title}">${title}</h3>
          <div class="work-meta">
            <span>${p.slides} 页</span>
            ${p.notesCount ? `<span>含备注</span>` : ''}
            ${p.reviewPendingPages?.length ? '<span>待复核</span>' : ''}
            ${p.exports?.length > 1 ? `<span>${p.exports.length} 个版本</span>` : ''}
            <span>${timeText(p.created || 0)}</span>
          </div>
        </div>
        <div class="work-actions">
          ${p.slidePaths?.length ? `<button class="btn work-preview-button" type="button" aria-haspopup="dialog" data-preview-work="${index}">预览</button>` : ''}
          ${p.slidePaths?.length && p.pptx ? `<button class="btn" type="button" data-edit-work="${index}">在线编辑</button>` : ''}
          ${p.pptx ? `<a class="btn" data-work-download="${index}" href="${workDownloadUrl(p.pptx)}">${p.reviewPendingPages?.length ? '下载待复核 PPTX' : '下载 PPTX'}</a>` : ''}
          <details class="work-menu">
            <summary class="btn" aria-label="管理作品 ${title}">⋯</summary>
            <div class="work-menu-items">
              <button class="btn" type="button" data-work-op="rename" data-work-index="${index}">改名</button>
              <button class="btn" type="button" data-work-op="delete" data-work-index="${index}">删除</button>
            </div>
          </details>
        </div>
      </article>`;
  }).join('') : `<div class="empty">${query ? '没有找到符合标题的作品。' : '生成的演示会出现在这里。'}</div>`;
}

async function changeWork(button){
  const work = works[Number(button.dataset.workIndex)];
  if (!work) return;
  const url = '/api/projects/' + encodeURIComponent(work.id);
  const rename = button.dataset.workOp === 'rename';
  const title = rename ? prompt('输入新标题',work.title) : null;
  if (rename ? title === null : !confirm(`删除作品「${work.title}」？`)) return;
  button.disabled = true;
  try {
    if (rename) await api(url+'/rename','POST',{title});
    else await api(url,'DELETE');
    await loadWorks();
    toast(rename ? '作品已改名' : '作品已删除');
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; }
}

function renderLive(job, live){
  closeLiveStream();
  workLiveJob = job;
  if (!job || (!live && job.state === 'failed')
      || (job.state === 'done' && works.some(project => project.id === job.project || project.job === job.id))) {
    $('#live').replaceChildren();
    return;
  }
  const panel = $('#live');
  panel.innerHTML = '<div class="live"><div class="lh"><span class="dot"></span><span class="lt"></span>' +
    '<span class="ls"></span></div><div class="bar"><i></i></div><div class="pgrid"></div></div>';
  let displayedPages = [];
  const draw = (j) => {
    workLiveJob = j;
    const pages = Array.isArray(j.pages) ? j.pages : [];
    updateLiveWorkPreview(j, pages);
    const run = !TERMINAL_STATES.has(j.state);
    const dot = panel.querySelector('.dot');
    dot.style.animation = run ? '' : 'none';
    dot.style.background = run ? '' : (j.state === 'failed' ? '#dc2626' : '#c9c4e0');
    panel.querySelector('.lt').textContent = run ? '正在制作'
      : (j.state === 'done' ? '已完成' : j.state === 'failed' ? '制作未完成' : '已取消');
    panel.querySelector('.ls').textContent = run ? (j.stage || '')
      : (j.state === 'done' ? `${pages.length} 页${j.artifacts?.pptx ? ' · 可下载' : ''}`
        : j.state === 'failed' ? jobError(j) : '');
    panel.querySelector('.bar i').style.width = `${Math.max(2, (j.progress || 0) * 100)}%`;
    const grid = panel.querySelector('.pgrid');
    if (pages.length !== displayedPages.length || pages.some((path, index) => path !== displayedPages[index])) {
      displayedPages = pages;
      grid.innerHTML = pages.map((path, index) => `
        <button class="pcard" type="button" aria-haspopup="dialog" data-preview-live="${index}" aria-label="预览第 ${index + 1} 页">
          <b>${String(index + 1).padStart(2,'0')}</b>
          <img src="${workSlideUrl(path, j.previewVersions)}" alt="" loading="lazy">
        </button>`).join('');
    } else {
      refreshWorkImages(grid, pages, j.previewVersions);
    }
  };
  draw(job);
  if (!live) return;
  liveSubscription = subscribeJob(job.id, j => {
    draw(j);
    if (TERMINAL_STATES.has(j.state)) {
      closeLiveStream();
      if (j.state === 'done') {
        setTimeout(() => { if (!$('#view-works').hidden) loadWorks(); }, 1200);
      }
    }
  });
}

function closeLiveStream(){
  if (!liveSubscription) return;
  liveSubscription.unsubscribe();
  liveSubscription = null;
}

function mountWorks(){
  $('#work-preview-notes-toggle').onclick = toggleWorkNotes;
  $('#work-preview-close').onclick = () => workViewer.close();
  $('#work-preview-prev').onclick = () => showWorkSlide(workPreview.index - 1);
  $('#work-preview-next').onclick = () => showWorkSlide(workPreview.index + 1);
  workImage.addEventListener('error', () => {
    if (!workViewer.open) return;
    workImage.hidden = true;
    $('#work-preview-error').hidden = false;
  });
  workThumbs.addEventListener('click', event => {
    const button = event.target.closest('[data-work-page]');
    if (button) showWorkSlide(Number(button.dataset.workPage));
  });
  workViewer.addEventListener('click', event => {
    if (event.target !== workViewer) return;
    const frame = workViewer.getBoundingClientRect();
    if (event.clientX < frame.left || event.clientX > frame.right ||
        event.clientY < frame.top || event.clientY > frame.bottom) workViewer.close();
  });
  workViewer.addEventListener('close', () => {
    closeWorkRefinement();
    workPreview = null;
    workImage.removeAttribute('src');
    workThumbs.replaceChildren();
    $('#work-preview-notes').hidden = true;
    $('#work-preview-notes').replaceChildren();
    $('#work-preview-exports').open = false;
  });
  document.addEventListener('keydown', event => {
    if (!workViewer.open || !workPreview || $('#slide-studio-editor')?.open || event.altKey || event.metaKey || event.ctrlKey ||
        event.target.closest?.('input,textarea,select,#work-redo-panel')) return;
    const pages = { ArrowLeft: workPreview.index - 1, ArrowRight: workPreview.index + 1, Home: 0, End: workPreview.pages.length - 1 };
    if (!Object.hasOwn(pages, event.key)) return;
    event.preventDefault();
    showWorkSlide(pages[event.key]);
  });
  $('#wlist').addEventListener('click', event => {
    const editBtn = event.target.closest('[data-edit-work]');
    if (editBtn) {
      const work = works[Number(editBtn.dataset.editWork)];
      if (work?.pptx) {
        if (work.job) markRead(work.job, true);
        openVisualEditor(work.id, work.pptx, 0, {
          onPublished: async () => { if (!$('#view-works').hidden) await loadWorks(); },
        });
      }
      return;
    }
    const button = event.target.closest('[data-preview-work]');
    const mutation = event.target.closest('[data-work-op]');
    if (mutation) {
      const menu = mutation.closest('details');
      menu.open = false;
      menu.querySelector('summary').focus();
      changeWork(mutation);
      return;
    }
    if (!button) return;
    const work = works[Number(button.dataset.previewWork)];
    if (!work) return;
    openProjectWork(work);
  });
  $('#live').addEventListener('click', event => {
    const button = event.target.closest('[data-preview-live]');
    const job = workLiveJob;
    if (!button || !Array.isArray(job?.pages)) return;
    if (!TERMINAL_STATES.has(job.state)) trackJob(job.id);
    const work = works.find(project => project.id === job.project);
    openWorkPreview(work?.title || '制作预览', job.pages, job.artifacts?.pptx,
      Number(button.dataset.previewLive), job.id, { versions: job.previewVersions, reviewPendingPages:job.reviewPendingPages });
  });
  document.addEventListener('click', event => {
    for (const menu of document.querySelectorAll('.work-menu[open], .work-export-wrap[open]')) {
      if (!menu.contains(event.target)) menu.open = false;
    }
  });
  $('#wlist').addEventListener('keydown', event => {
    const menu = event.target.closest('.work-menu[open]');
    if (event.key === 'Escape' && menu) {
      menu.open = false;
      menu.querySelector('summary').focus();
    }
  });
  $('#work-search').oninput = renderWorks;
  $('#wlist').addEventListener('click', event => {
    const link = event.target.closest('[data-work-download]');
    if (link && works[Number(link.dataset.workDownload)]?.job) markRead(works[Number(link.dataset.workDownload)].job, true);
  });
  observeAccountReset(({ reason } = {}) => {
    closeLiveStream();
    works = [];
    worksLoaded = false;
    workLiveJob = null;
    if (workViewer.open) workViewer.close();
    $('#live')?.replaceChildren();
    if (reason === 'switch' && !$('#view-works')?.hidden) loadWorks();
  });
}

export {
  closeLiveStream,
  loadWorks,
  mountWorks,
  openWorkPreview,
  workDownloadUrl,
  workImage,
  workPreview,
  workSlideUrl,
};

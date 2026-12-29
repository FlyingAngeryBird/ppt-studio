// Visual editor handoff, page regeneration, narration and export actions.

import { api, fetchWithTimeout, handleUnauthorized, observeAccountReset } from './api.js';
import { openVisualEditor } from './visual-editor.js';
import { availableModels, catalogs } from './create.js';
import { subscribeJob } from './sse.js';
import { TERMINAL_STATES } from './state.js';
import { markRead } from './tasks.js';
import { $, jobError, toast } from './utils.js';
import { loadWorks, openWorkPreview, workImage, workPreview } from './works.js';

const workRedo = $('#work-redo-panel');

const workStatus = $('#work-postprocess-status');

const busyProjects = new Set();

function setWorkStatus(text, downloadLink = null){
  workStatus.hidden = !text && !downloadLink;
  workStatus.replaceChildren();
  if (text) workStatus.append(document.createTextNode(text));
  if (downloadLink) {
    if (text) workStatus.append(document.createTextNode(' '));
    const a = document.createElement('a');
    a.href = downloadLink.href;
    a.download = downloadLink.filename;
    a.textContent = downloadLink.label || '点击手动保存';
    a.style.textDecoration = 'underline';
    workStatus.append(a);
  }
}

function closeWorkRefinement(){
  workRedo.hidden = true;
  $('#work-redo').setAttribute('aria-expanded','false');
  workImage.hidden = false;
  setWorkStatus('');
}

function syncWorkTools(){
  const enabled = Boolean(workPreview?.projectId && workPreview?.pptx);
  const busy = Boolean(workPreview?.busy || (workPreview?.projectId && busyProjects.has(workPreview.projectId)));
  $('#work-tool-bar').hidden = !enabled;
  for (const button of $('#work-tool-bar').querySelectorAll('button')) button.disabled = busy;
  const canVisualEdit = enabled && !busy;
  workImage.classList.toggle('is-editable', canVisualEdit);
  workImage.title = canVisualEdit ? '双击进入在线精修' : '';
  if (enabled) {
    const caps = catalogs?.capabilities;
    if (caps?.visual_review === false) {
      $('#work-pdf').disabled = true;
      $('#work-png').disabled = true;
    }
    if (caps?.narration?.edge === false) $('#work-narration').disabled = true;
  }
}

function launchVisualEditor(){
  if (!workPreview?.projectId || !workPreview?.pptx || workPreview.busy) return;
  closeWorkRefinement();
  openVisualEditor(workPreview.projectId, workPreview.pptx, workPreview.index, {
    onPublished: async (work, nextIdx) => {
      if (workPreview?.projectId === work.id) openProjectWork(work, nextIdx);
      if (!$('#view-works').hidden) await loadWorks();
    },
  });
}

function openProjectWork(work, index = 0){
  if (work.job) markRead(work.job, true);
  openWorkPreview(work.title, work.slidePaths, work.pptx, index, null, {
    projectId:work.id, exports:work.exports, notesCount:work.notesCount, model:work.model, visualReview:work.visualReview,
    reviewPendingPages:work.reviewPendingPages
  });
}

async function openCurrentWork(id, index = 0){
  const data = await api('/api/projects/' + encodeURIComponent(id));
  if (!data.slidePaths?.length) throw new Error('作品已不可用。');
  openProjectWork(data, index);
}

function workEndpoint(preview){
  return '/api/projects/' + encodeURIComponent(preview.projectId);
}

async function downloadWorkFormat(kind){
  const preview = workPreview;
  if (!preview?.projectId || !preview?.pptx) return;
  if (preview.busy || busyProjects.has(preview.projectId)) return;
  const pid = preview.projectId;
  const rawTitle = ($('#work-preview-title')?.textContent || 'presentation').replace(/\s*·\s*待复核$/, '').trim() || 'presentation';
  const filename = rawTitle + (kind === 'pdf' ? '.pdf' : '-PNG.zip');
  preview.busy = true;
  busyProjects.add(pid);
  syncWorkTools();
  setWorkStatus(kind === 'pdf' ? '正在导出 PDF…' : '正在导出高清 PNG 压缩包…');
  try {
    const response = await fetchWithTimeout(
      workEndpoint(preview) + '/export/' + kind + '?pptx=' + encodeURIComponent(preview.pptx),
      { cache: 'no-store' },
      180000,
    );
    if (!response.ok) {
      const errData = await response.json().catch(() => ({}));
      if (handleUnauthorized(response, errData)) throw new Error('登录状态已过期，正在前往登录…');
      throw new Error(errData.error?.message || '导出失败，请稍后重试。');
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    if (preview === workPreview) {
      setWorkStatus('已生成下载文件，如未自动保存请', { href: url, filename, label: '点击下载' });
    }
  } catch (error) {
    if (preview === workPreview) setWorkStatus(error.message || '导出失败，请重试。');
  } finally {
    preview.busy = false;
    busyProjects.delete(pid);
    if (preview === workPreview) syncWorkTools();
  }
}

async function submitRefinement(payload){
  const preview = workPreview;
  if (!preview?.projectId || !preview?.pptx) return;
  if (preview.busy || busyProjects.has(preview.projectId)) return;
  const pid = preview.projectId;
  const index = preview.index;
  closeWorkRefinement();
  preview.busy = true;
  busyProjects.add(pid);
  syncWorkTools();
  setWorkStatus('正在提交…');
  try {
    const job = await api(workEndpoint(preview) + '/postprocess', 'POST', {...payload, pptx:preview.pptx});
    subscribeRefinement(preview, pid, index, job);
  } catch (error) {
    preview.busy = false;
    busyProjects.delete(pid);
    if (preview === workPreview) { syncWorkTools(); setWorkStatus(error.message); }
  }
}

function subscribeRefinement(preview, pid, index, initial){
  let finished = false;
  let sub = null;
  async function update(job, meta = {}){
    if (finished) return;
    if (meta.synthetic && meta.status === 404) {
      job = { state: 'failed', error: { message: '这条精修任务记录已不可用。请重新打开作品。' } };
    }
    if (!TERMINAL_STATES.has(job.state)) {
      if (preview === workPreview) setWorkStatus(job.stage || '正在处理…');
      return;
    }
    finished = true;
    sub?.unsubscribe();
    preview.busy = false;
    busyProjects.delete(pid);
    if (preview !== workPreview) {
      toast(job.state === 'done' ? '作品已发布新版' : jobError(job));
      if (!$('#view-works').hidden) loadWorks();
      return;
    }
    if (job.state === 'done') {
      let lastErr = null;
      for (let attempt = 0; attempt < 3; attempt++) {
        try {
          await openCurrentWork(pid, index);
          setWorkStatus('已发布新版 PPTX。');
          if (!$('#view-works').hidden) loadWorks();
          return;
        } catch (error) {
          lastErr = error;
          await new Promise(r => setTimeout(r, 400 * (attempt + 1)));
        }
      }
      syncWorkTools();
      setWorkStatus(lastErr?.message || '已发布新版，刷新预览失败，请重新打开作品。');
    } else {
      syncWorkTools();
      setWorkStatus(job.state === 'cancelled' ? '操作已取消。' : jobError(job));
    }
  }
  update(initial);
  if (!finished) sub = subscribeJob(initial.id, update);
}

function mountEditor(){
  $('#work-edit-visual').onclick = launchVisualEditor;
  workImage.ondblclick = launchVisualEditor;
  $('#work-redo').onclick = () => {
    if (!workRedo.hidden) { closeWorkRefinement(); return; }
    closeWorkRefinement();
    workRedo.hidden = false;
    $('#work-redo').setAttribute('aria-expanded','true');
    $('#work-redo-page').textContent = workPreview.index + 1;
    $('#work-redo-text').value = '';
    const models = availableModels('dialog', {visualReview:workPreview.visualReview});
    const select = $('#work-redo-model');
    select.replaceChildren(...models.map(option => option.cloneNode(true)));
    if (models.some(option => option.value === workPreview.model)) select.value = workPreview.model;
    workRedo.querySelector('button').disabled = !models.length;
    if (!models.length) setWorkStatus('当前没有可用的重做模型，请等待冷却恢复。');
    $('#work-redo-text').focus();
  };
  workRedo.onsubmit = event => {
    event.preventDefault();
    if (workPreview.busy) return;
    submitRefinement({action:'redo', page:workPreview.index,
      instruction:$('#work-redo-text').value.trim(), model:$('#work-redo-model').value});
  };
  $('#work-narration').onclick = () => submitRefinement({action:'narration'});
  $('#work-pdf').onclick = () => downloadWorkFormat('pdf');
  $('#work-png').onclick = () => downloadWorkFormat('png');
  observeAccountReset(() => { busyProjects.clear(); });
}

export {
  closeWorkRefinement,
  mountEditor,
  openCurrentWork,
  openProjectWork,
  syncWorkTools,
};

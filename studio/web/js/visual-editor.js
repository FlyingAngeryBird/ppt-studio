// Fullscreen visual slide editor orchestrator: session loading, image upload,
// keyboard shortcuts, SSE save/publish tracking and reload synchronization.

import { api, csrfHeaders, fetchWithTimeout, handleUnauthorized, loadSession, observeAccountReset } from './api.js';
import { EditorCanvas } from './editor-canvas.js';
import { EditorPanel } from './editor-panel.js';
import { EditorStore } from './editor-store.js';
import { subscribeJob } from './sse.js';
import { TERMINAL_STATES } from './state.js';
import { $, jobError, toast } from './utils.js';

let dialog = null;
let store = null;
let canvas = null;
let panel = null;
let fileInput = null;
let statusEl = null;
let noticeEl = null;
let stageWrapEl = null;
let pendingImageTargetId = null;
let activePublishedCallback = null;
let activePublishSub = null;
let openSeq = 0;
let mounted = false;

function setStatus(text, isError = false) {
  if (!statusEl) return;
  statusEl.textContent = text || '';
  statusEl.classList.toggle('is-error', Boolean(isError));
}

function setCanvasNotice(text = '', { isError = false } = {}) {
  if (!noticeEl || !stageWrapEl) return;
  if (!text) {
    noticeEl.hidden = true;
    noticeEl.textContent = '';
    noticeEl.classList.remove('is-error');
    stageWrapEl.hidden = false;
  } else {
    noticeEl.hidden = false;
    noticeEl.textContent = text;
    noticeEl.classList.toggle('is-error', Boolean(isError));
    stageWrapEl.hidden = true;
  }
}

function ensureMounted() {
  if (mounted) return;
  dialog = $('#slide-studio-editor');
  if (!dialog) return;
  statusEl = dialog.querySelector('#sse-status');
  noticeEl = dialog.querySelector('#sse-canvas-notice');
  stageWrapEl = dialog.querySelector('#sse-stage-wrap');
  fileInput = dialog.querySelector('#sse-image-file');

  store = new EditorStore();
  canvas = new EditorCanvas({
    viewport: dialog.querySelector('#sse-canvas-viewport'),
    stageWrap: dialog.querySelector('#sse-stage-wrap'),
    svgHost: dialog.querySelector('#sse-svg-stage'),
    overlay: dialog.querySelector('#sse-overlay'),
    contextMenu: dialog.querySelector('#sse-context-menu'),
    store,
    onRequestReplaceImage: targetId => triggerImageReplace(targetId),
    onStatus: msg => setStatus(msg),
    onScaleChange: () => panel?.renderZoomHud(),
  });
  panel = new EditorPanel({
    root: dialog,
    store,
    canvas,
    onReplaceImage: targetId => triggerImageReplace(targetId),
    onSave: () => saveAndPublish(),
    onClose: () => requestClose(),
    onStatus: msg => setStatus(msg),
  });

  store.subscribe(reason => {
    if (['session', 'page', 'pages', 'history'].includes(reason)) {
      canvas.renderActivePage();
    } else if (reason === 'zoom') {
      canvas.updateScale();
    } else {
      canvas.renderOverlay();
    }
    panel.renderAll(reason);
  });

  fileInput.onchange = async () => {
    const file = fileInput.files?.[0];
    const targetId = pendingImageTargetId;
    fileInput.value = '';
    pendingImageTargetId = null;
    if (!file || !targetId || !store.session) return;
    await uploadReplacementImage(targetId, file);
  };

  dialog.addEventListener('cancel', ev => {
    ev.preventDefault();
    if (panel?.hasOpenPopover()) {
      panel.closeActivePopovers({ restore: true, refocus: true });
      return;
    }
    requestClose();
  });

  document.addEventListener('keydown', ev => {
    if (!dialog?.open || store.busy) return;
    const inInput = Boolean(ev.target.closest?.('input,textarea,select,[contenteditable]'));
    const mod = ev.metaKey || ev.ctrlKey;

    if (mod && ev.key.toLowerCase() === 's') {
      ev.preventDefault();
      canvas.closeInlineEditor(true);
      panel?.flushPendingInputs();
      if (store.changeSummary().hasChanges) saveAndPublish();
      return;
    }
    if (inInput) return;

    if (ev.code === 'Space' && !mod && !ev.altKey && !canvas.inlineEditor) {
      ev.preventDefault();
      canvas.setSpacePan(true);
      return;
    }

    if (mod && (ev.key === '+' || ev.key === '=')) {
      ev.preventDefault();
      canvas.stepZoom(1);
      return;
    }
    if (mod && ev.key === '-') {
      ev.preventDefault();
      canvas.stepZoom(-1);
      return;
    }
    if (mod && ev.key === '0') {
      ev.preventDefault();
      canvas.setZoomAnchored('fit');
      return;
    }
    if (mod && ev.key === '1') {
      ev.preventDefault();
      canvas.setZoomAnchored(1);
      return;
    }
    if (mod && ev.key === '\\') {
      ev.preventDefault();
      panel?.toggleRail();
      return;
    }

    if (mod && ev.key.toLowerCase() === 'z') {
      ev.preventDefault();
      if (ev.shiftKey) {
        if (store.redo()) setStatus('已重做上一步操作。');
      } else if (store.undo()) {
        setStatus('已撤销上一步操作。');
      }
      return;
    }
    if (mod && ev.key.toLowerCase() === 'y') {
      ev.preventDefault();
      if (store.redo()) setStatus('已重做上一步操作。');
      return;
    }
    if (mod && ev.key.toLowerCase() === 'd') {
      ev.preventDefault();
      canvas.duplicateSelection();
      return;
    }
    if (ev.key === 'Delete' || ev.key === 'Backspace') {
      if (store.selectedIds.size) {
        ev.preventDefault();
        canvas.deleteSelection();
      }
      return;
    }
    if (ev.key === 'Escape') {
      if (panel?.hasOpenPopover()) {
        ev.preventDefault();
        panel.closeActivePopovers({ restore: true, refocus: true });
        return;
      }
      if (panel?.zoomMenu && !panel.zoomMenu.hidden) {
        ev.preventDefault();
        panel._closeZoomMenu();
        return;
      }
      if (store.selectedIds.size) {
        ev.preventDefault();
        store.setSelection([]);
      }
      return;
    }
    if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(ev.key) && store.selectedIds.size) {
      ev.preventDefault();
      const step = ev.shiftKey ? 10 : 1;
      const dx = ev.key === 'ArrowLeft' ? -step : ev.key === 'ArrowRight' ? step : 0;
      const dy = ev.key === 'ArrowUp' ? -step : ev.key === 'ArrowDown' ? step : 0;
      canvas.nudgeSelection(dx, dy);
    }
  });

  document.addEventListener('keyup', ev => {
    if (ev.code === 'Space') canvas?.setSpacePan(false);
  });
  window.addEventListener('blur', () => canvas?.setSpacePan(false));

  window.addEventListener('beforeunload', ev => {
    if (dialog?.open && store?.changeSummary().hasChanges) {
      ev.preventDefault();
      ev.returnValue = '';
    }
  });

  observeAccountReset(() => {
    openSeq += 1;
    activePublishSub?.unsubscribe();
    activePublishSub = null;
    if (dialog?.open) {
      panel?.closeActivePopovers({ restore: true });
      canvas?.closeInlineEditor(false);
      canvas?.closeContextMenu();
      dialog.close();
    }
    store?.reset();
    setStatus('');
  });

  mounted = true;
}

function triggerImageReplace(targetId) {
  if (!fileInput || store.busy) return;
  pendingImageTargetId = targetId;
  fileInput.click();
}

async function uploadReplacementImage(targetId, file) {
  if (!store.session) return;
  const pid = store.session.projectId;
  setStatus(`正在上传图片「${file.name}」…`);
  store.setBusy(true, 'uploading');
  try {
    const url = `/api/projects/${encodeURIComponent(pid)}/editor/images?name=${encodeURIComponent(file.name)}`;
    const doUpload = async (csrfRetried = false) => {
      await loadSession().catch(() => null);
      const res = await fetchWithTimeout(url, {
        method: 'POST',
        headers: csrfHeaders({ 'Content-Type': file.type || 'application/octet-stream' }),
        body: file,
      }, 120000);
      const data = await res.json().catch(() => ({}));
      if (res.status === 403 && data?.error?.code === 'csrf_failed' && !csrfRetried) {
        const refreshed = await loadSession({ force: true }).catch(() => null);
        if (refreshed?.csrfToken) return doUpload(true);
      }
      return { response: res, data };
    };
    const { response, data } = await doUpload();
    if (handleUnauthorized(response, data)) throw new Error('登录状态已过期，正在前往登录…');
    if (!response.ok) throw new Error(data.error?.message || '图片上传失败。');
    canvas.applyReplaceImage(targetId, {
      assetToken: data.assetToken,
      previewUrl: data.url,
      fit: 'slice',
    });
    setStatus(`已替换为「${file.name}」，点击「保存并发布新版」写入 PPTX。`);
  } catch (error) {
    setStatus(error.message || '图片上传失败。', true);
  } finally {
    store.setBusy(false);
  }
}

function requestClose() {
  if (!dialog?.open || (store?.busy && store?.busyMode === 'publishing')) return;
  if (store?.changeSummary().hasChanges) {
    if (!confirm('当前仍有未保存的修改，确定放弃修改并关闭精修台？')) return;
  }
  openSeq += 1;
  activePublishSub?.unsubscribe();
  activePublishSub = null;
  panel?.closeActivePopovers({ restore: true });
  canvas.closeInlineEditor(false);
  canvas.closeContextMenu();
  dialog.close();
  store.reset();
  setStatus('');
}

async function openVisualEditor(projectId, pptx, pageIndex = 0, { onPublished = null } = {}) {
  if (window.innerWidth < 860) {
    const proceed = confirm('检测到当前为手机或窄屏窗口，在线精修画布推荐在企业微信电脑端使用。是否仍要继续打开？');
    if (!proceed) return;
  }
  ensureMounted();
  if (!dialog) return;
  const seq = ++openSeq;
  activePublishSub?.unsubscribe();
  activePublishSub = null;
  activePublishedCallback = onPublished;
  if (!dialog.open) dialog.showModal();
  setCanvasNotice('正在加载可编辑幻灯片…');
  setStatus('正在加载可编辑幻灯片…');
  store.setBusy(true, 'loading');
  try {
    const url = `/api/projects/${encodeURIComponent(projectId)}/editor/session?pptx=${encodeURIComponent(pptx)}`;
    const session = await api(url, 'GET', undefined, { timeoutMs: 90000 });
    if (seq !== openSeq || !dialog.open) return;
    setCanvasNotice('');
    store.loadSession(session, pageIndex);
    setStatus(session.native
      ? '已进入原稿保真精修台：修改完成后点击「保存并发布新版」，未改页将保持原样。'
      : '已进入在线精修台：可跨多页自由编辑，完成后点击「保存并发布新版」一次导出。');
  } catch (error) {
    if (seq !== openSeq) return;
    store.setBusy(false);
    const msg = error.message || '无法加载在线编辑器。';
    const hint = msg.includes('未知路径') ? '后端服务尚未重启到新版（找不到 /editor/session 接口），请重启 ./start.sh 后刷新页面。' : msg;
    setCanvasNotice(hint, { isError: true });
    setStatus(hint, true);
    toast(hint);
  }
}

async function saveAndPublish() {
  if (!store?.session || store.busy) return;
  canvas.closeInlineEditor(true);
  panel?.flushPendingInputs();
  if (!store.changeSummary().hasChanges) {
    setStatus('尚未对作品做出修改。');
    return;
  }
  const pid = store.session.projectId;
  const activeIdx = Math.max(0, store.activeIndex());
  let tx;
  try {
    tx = store.buildTransaction();
  } catch (error) {
    setStatus(error.message, true);
    return;
  }
  store.setBusy(true, 'publishing');
  setStatus('正在提交精修任务…');
  try {
    const job = await api(`/api/projects/${encodeURIComponent(pid)}/postprocess`, 'POST', tx);
    subscribePublish(pid, activeIdx, job);
  } catch (error) {
    store.setBusy(false);
    setStatus(error.message || '提交保存失败。', true);
  }
}

function subscribePublish(pid, activeIdx, initial) {
  activePublishSub?.unsubscribe();
  activePublishSub = null;
  let finished = false;

  async function handle(job, meta = {}) {
    if (finished) return;
    if (meta.synthetic && meta.status === 404) {
      job = { state: 'failed', error: { message: '保存任务记录已不可用。' } };
    }
    if (!TERMINAL_STATES.has(job.state)) {
      setStatus(job.stage || '正在封装新版 PPTX…');
      return;
    }
    finished = true;
    activePublishSub?.unsubscribe();
    activePublishSub = null;
    if (job.state === 'done') {
      setStatus('新版 PPTX 已发布，正在同步最新画布…');
      let lastError = null;
      for (let attempt = 0; attempt < 3; attempt++) {
        try {
          const refreshedWork = await api('/api/projects/' + encodeURIComponent(pid));
          const nextIdx = Math.min(activeIdx, Math.max(0, (refreshedWork.slidePaths?.length || 1) - 1));
          if (dialog?.open) {
            const freshSession = await api(
              `/api/projects/${encodeURIComponent(pid)}/editor/session?pptx=${encodeURIComponent(refreshedWork.pptx)}`,
              'GET', undefined, { timeoutMs: 90000 },
            );
            if (dialog?.open) {
              store.loadSession(freshSession, nextIdx);
              setStatus('已发布新版 PPTX（旧版已自动保留在历史版本中）。');
            }
          }
          toast('已发布新版 PPTX');
          await activePublishedCallback?.(refreshedWork, nextIdx);
          return;
        } catch (error) {
          lastError = error;
          await new Promise(r => setTimeout(r, 400 * (attempt + 1)));
        }
      }
      store.setBusy(false);
      setStatus(lastError?.message || '发布完成，但刷新画布失败。', true);
    } else {
      store.setBusy(false);
      setStatus(job.state === 'cancelled' ? '保存已取消。' : jobError(job), true);
    }
  }

  handle(initial);
  if (!finished) activePublishSub = subscribeJob(initial.id, handle);
}

export { openVisualEditor };

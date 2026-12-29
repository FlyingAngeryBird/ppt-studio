// A published production is immutable. All revisions below create a separate project.
import { api } from './api.js';
import { bindDraft, createDraft, editPayload, previewDraft, syncDraftAction } from './draft-edits.js';
import { htmlText } from './utils.js';

export function bindDraftCopy(button, job, renderBlueprint, opened) {
  const available = job?.state === 'done' && job.actions?.includes('copy_draft');
  button.hidden = !available;
  button.onclick = available ? () => openCopy(job, renderBlueprint, opened) : null;
}

async function openCopy(job, renderBlueprint, opened) {
  const url = '/api/jobs/' + encodeURIComponent(job.id) + '/draft';
  const dialog = document.createElement('dialog');
  dialog.className = 'draft-dialog';
  dialog.setAttribute('aria-label', '修改后另存');
  const checks = [job.options?.visualReview && '视觉巡检', job.options?.narrationAudio && '旁白'].filter(Boolean);
  dialog.innerHTML = `<header><h2>修改后另存</h2>
    <button type="button" class="btn" data-close>取消</button></header>
    <div class="draft-scroll">
      <p>${htmlText(job.title || '当前稿件')} · 原作保留，确认后创建一个新制作任务。${checks.length ? '沿用原稿的' + checks.join('与') + '设置。' : ''}</p>
      <div class="proposal-card">正在核对交付记录…</div>
    </div>
    <footer><span role="status"></span>
      <button type="button" class="btn primary" data-default-text="预览修改" disabled>预览修改</button></footer>`;
  const card = dialog.querySelector('.proposal-card');
  const status = dialog.querySelector('[role="status"]');
  const start = dialog.querySelector('[data-default-text]');
  const cancel = dialog.querySelector('[data-close]');
  cancel.onclick = () => dialog.close();
  dialog.onclose = () => dialog.remove();
  let creating = false;
  dialog.oncancel = event => { if (creating) event.preventDefault(); };
  document.body.append(dialog);
  dialog.showModal();
  try {
    const response = await api(url, 'POST', {action:'open'});
    if (!dialog.open) return;
    const st = {jobId:job.id, copyUrl:url, blueprint:response.blueprint, pageTitles:new Map(), draft:createDraft(response.review)};
    function draw() {
      if (!dialog.open) return;
      card.innerHTML = `<div data-draft-status aria-live="polite"></div>${renderBlueprint(st.blueprint, {},
        response.layouts, st.blueprint.theme, st.pageTitles, st.draft)}`;
      bindDraft(card, st, draw, start);
    }
    draw();
    const payload = () => ({
      ...(st.pageTitles.size ? {pageTitles:Object.fromEntries(st.pageTitles)} : {}),
      ...editPayload(st.draft),
      ...(st.draft.preview ? {reviewToken:st.draft.preview.reviewToken} : {})
    });
    start.onclick = async () => {
      if (creating) return;
      status.textContent = '';
      if (!st.draft.preview) {
        return previewDraft(st, payload, finished => {
          if (!dialog.open) return;
          if (!finished) return syncDraftAction(st, start);
          draw();
          dialog.querySelector('.draft-scroll').scrollTop = 0;
        });
      }
      creating = true;
      start.disabled = cancel.disabled = true;
      card.inert = true;
      status.textContent = '正在保存修订版…';
      try {
        const next = await api(url, 'POST', {action:'copy', confirmed:payload()}, {timeoutMs:30000});
        dialog.close();
        opened(next.id);
      } catch (error) {
        status.textContent = error.message;
        creating = false;
        card.inert = false;
        start.disabled = cancel.disabled = false;
      }
    };
  } catch (error) {
    card.textContent = error.message;
  }
}

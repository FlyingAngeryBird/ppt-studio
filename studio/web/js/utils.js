// DOM lookup, notifications, labels and escaping.

const $ = (s) => document.querySelector(s);

function toast(msg){
  const t = $('#toast'); t.textContent = msg; t.classList.add('on');
  clearTimeout(t._h); t._h = setTimeout(()=>t.classList.remove('on'), 2600);
}

function htmlText(value){
  const entities = { '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;' };
  return String(value ?? '').replace(/[&<>"']/g, c => entities[c]);
}

function previewUrl(path){
  return '/api/preview?path=' + encodeURIComponent(path);
}

function jobError(job){
  const code = String(job?.error?.code || '');
  const codeUpper = code.toUpperCase();
  const message = job?.error?.message?.trim() || '';
  if (/AccountOverdueError/.test(message)) return '火山方舟账户欠费，模型暂时无法回复。账户恢复后可以重试。';
  if (codeUpper === 'MISSING_CREDENTIAL') return '模型凭据缺失，请确认引擎已配置。';
  if (codeUpper === 'QUOTA') return '模型服务额度不足。额度恢复后可在这里重试。';
  if (['SERVER', 'STREAM_CLOSED', 'TIMEOUT', 'TRANSPORT'].includes(codeUpper)) return '模型服务中断，请稍后重试。';
  if (codeUpper === 'RATE_LIMIT') {
    const retryAt = job?.error?.retryAt;
    if (!Number.isFinite(retryAt)) return '模型服务暂时限流，请稍后重试。';
    if (retryAt <= Date.now()/1000) return '模型额度恢复时间已到，可以重试。';
    const reset = new Date(retryAt * 1000).toLocaleString('zh-CN', {
      timeZone:'Asia/Shanghai', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23'
    });
    return `模型套餐用量已达上限，请在 ${reset}（北京时间）后重试。`;
  }
  if (code === 'orphaned' && job?.exportCheckpoint) return '服务重启中断了导出。';
  if (code === 'orphaned') return (job?.checkpointPages || 0) > 0
    ? '服务重启时制作中断，可以从草稿继续。' : '服务重启时任务中断，可以在这里重新制作。';
  if (/native binding/i.test(message)) return '制作引擎启动失败，运行时组件没有加载。';
  return /[\p{L}\p{N}]/u.test(message) ? message : '制作引擎未能完成这次任务。';
}

function retryLabel(job, fallback){
  if (job?.exportCheckpoint) return '重试导出';
  return (job?.checkpointPages || 0) > 0 ? '继续制作' : fallback;
}

function reviewPendingText(record){
  const pages = record?.reviewPendingPages;
  if (!pages?.length) return '';
  const affected = pages.length > 8 ? `${pages.length} 页` : `第 ${pages.join('、')} 页`;
  return `视觉巡检未完成，${affected}待复核。`;
}

function clockDuration(seconds){
  if (!Number.isFinite(seconds)) return '0:00';
  const value = Math.max(0, Math.floor(seconds));
  return Math.floor(value / 60) + ':' + String(value % 60).padStart(2, '0');
}

function timeText(seconds){
  if (!Number.isFinite(seconds) || seconds <= 0) return '-';
  const d = new Date(seconds * 1000);
  if (Number.isNaN(d.getTime())) return '-';
  return d.toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'});
}

function localJSON(key){
  try { return JSON.parse(localStorage.getItem(key)) || {}; } catch { return {}; }
}

function isPopoverOpen(el){
  if (!el) return false;
  if (typeof el.showPopover === 'function') {
    try { return el.matches(':popover-open'); } catch {}
  }
  return !el.hidden;
}

function safeShowPopover(el){
  if (!el) return;
  if (typeof el.showPopover === 'function') {
    try {
      if (!el.matches(':popover-open')) el.showPopover();
      return;
    } catch {}
  }
  el.hidden = false;
}

function safeHidePopover(el){
  if (!el) return;
  if (typeof el.hidePopover === 'function') {
    try {
      if (el.matches(':popover-open')) el.hidePopover();
      return;
    } catch {}
  }
  el.hidden = true;
}

export {
  $,
  clockDuration,
  htmlText,
  isPopoverOpen,
  jobError,
  localJSON,
  previewUrl,
  retryLabel,
  reviewPendingText,
  safeHidePopover,
  safeShowPopover,
  timeText,
  toast,
};

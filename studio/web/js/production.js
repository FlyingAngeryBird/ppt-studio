// Live production progress, previews and milestones.

import { api } from './api.js';
import { go } from './app.js';
import { sourcePreviews, uploadPreviewUrl } from './attachments.js';
import { creation, productionError, renderBlueprint, renderCreationPreview, submittingCreation } from './conversation.js';
import { bindDraftCopy } from './draft-copy.js';
import { loadCatalogs } from './create.js';
import { openCurrentWork } from './editor.js';
import { reviewText } from './draft-edits.js';
import { TERMINAL_STATES, previewState } from './state.js';
import { markRead, trackJob, tracking } from './tasks.js';
import { CANVAS_TEXT, renderTemplates } from './templates.js';
import { $, clockDuration, htmlText, retryLabel, reviewPendingText, toast } from './utils.js';
import { workDownloadUrl, workSlideUrl } from './works.js';

const ACTIVITY_LABELS = {
  starting: '启动制作引擎',
  reading: '读取项目资料',
  searching: '检索公开资料',
  fetching: '读取网页来源',
  waiting_agent: '等待协作结果',
  converting: '转换参考资料',
  sources_ready: '上传资料已就绪',
  template: '应用模板',
  template_ready: '已套用模板',
  draft_restored: '已恢复上次制作的页面',
  image_search: '查找配图',
  image_gen: '生成配图',
  ocr: '识别图片文字',
  image_layers: '拆分图片图层',
  research_ready: '已保存资料调研记录',
  outline: '整理演示提纲',
  outline_ready: '已保存演示提纲',
  writing: '编排演示内容',
  drafting: '正在构思和撰写逐页内容',
  draft_received: '正在接收逐页草稿',
  designing: '绘制幻灯片',
  slide_ready: '已生成幻灯片',
  image_review: '查看图片和页面预览',
  checking: '检查页面与排版',
  visual_review: '视觉渲染巡检',
  visual_review_deferred: '视觉巡检中断，继续导出',
  repairing: '修正当前成稿',
  repair_started: '开始修正成稿',
  repair_finished: '已完成本轮修正',
  review_registered: '登记已审阅页面',
  page_content: '提取当前页面文字',
  notes_synced: '核对逐页讲稿',
  authoring_ready: '成稿已交给 Studio 导出',
  narration: '合成 AI 旁白配音',
  exporting: '导出 PowerPoint',
  exported: '已生成 PowerPoint 文件',
  completed: '制作完成',
  failed: '制作失败',
  cancelled: '制作已取消'
};

const activityTime = new Intl.DateTimeFormat('zh-CN', {
  hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23'
});

const MODE_ACTIVITY_LABELS = {
  image: {
    converting: '归一化原图与提取文字',
    sources_ready: '原图预处理与 OCR 已就绪',
    reading: '解析原图结构与文字坐标',
    image_review: '核对原图与页面视觉细节',
    image_layers: '拆分层级并校验图层配准',
    image_gen: '生成无字底图与独立图层',
    ocr: '校对页面可编辑文字',
    designing: '重建可编辑幻灯片页面',
    checking: '检查页面排版与溢出',
    visual_review: '核对整页视觉还原效果',
    repairing: '定向修正页面细节',
    authoring_ready: '页面就绪，开始封装导出',
  },
  doc: {
    converting: '解析上传文档内容',
    fetching: '抓取网页参考资料',
    sources_ready: '文档资料已解析就绪',
    reading: '梳理文档结构与核心要点',
    outline: '提炼演示大纲与分页规划',
    designing: '按大纲逐页绘制幻灯片',
    checking: '检查文字溢出与排版规范',
    visual_review: '逐页视觉排版巡检',
    authoring_ready: '页面就绪，开始封装导出',
  },
  beautify: {
    converting: '解析原稿 PPTX 结构与文本',
    sources_ready: '原稿内容清单已就绪',
    reading: '核对原稿文字与数据边界',
    outline: '规划升级版视觉与版式方案',
    designing: '保持原文 1:1 逐页美化重绘',
    checking: '核对原文完整度与排版规范',
    visual_review: '逐页美化视觉巡检',
    authoring_ready: '美化稿就绪，开始封装导出',
  },
  edit: {
    converting: '导入可编辑原稿 PPTX',
    sources_ready: '原稿页面已载入',
    reading: '定位需要修改的目标页面',
    designing: '在原稿基础上精准修改页面',
    checking: '核对未改动页与修改效果',
    authoring_ready: '修改完成，开始封装导出',
  },
  extract: {
    converting: '解析参考 PPTX 母版与版式',
    sources_ready: '参考原稿已就绪',
    reading: '提取配色、字体与组件风格',
    writing: '生成可复用模板工作区规范',
    checking: '校验模板文件结构与预览',
    completed: '模板已提炼并加入模板广场',
  },
  narration: {
    reading: '读取逐页演讲备注',
    narration: '合成逐页 AI 旁白音频',
    exporting: '将旁白同步封装进 PPTX',
  },
  redo: {
    converting: '载入目标原生页面',
    designing: '按要求重绘当前页面',
    checking: '核对单页版式与一致性',
    exporting: '将重绘页写回成品 PPTX',
  },
};

function effectiveJobKind(job){
  const pp = job?.postprocessAction || job?.postprocess?.action;
  if (pp === 'narration') return 'narration';
  if (pp === 'redo' || pp === 'text' || pp === 'visual_edit') return 'redo';
  return job?.mode || 'dialog';
}

function friendlyActivityLabel(entry, job){
  if (entry.message) return entry.message;
  const kind = effectiveJobKind(job);
  if (entry.code === 'draft_received' && Number.isInteger(entry.received) && entry.received > 0)
    return `已接收 ${entry.received} 页草稿，待校验`;
  if (entry.code === 'slide_ready' && entry.pages) {
    return kind === 'image' ? `已重建第 ${entry.pages} 页可编辑幻灯片`
      : kind === 'beautify' ? `已美化第 ${entry.pages} 页幻灯片`
      : `已生成第 ${entry.pages} 页幻灯片`;
  }
  const map = MODE_ACTIVITY_LABELS[kind];
  if (map && Object.hasOwn(map, entry.code)) return map[entry.code];
  return ACTIVITY_LABELS[entry.code] || entry.code;
}

function latestLiveActivity(job){
  const activity = Array.isArray(job?.activity) ? job.activity.at(-1) : null;
  if (!activity || !Object.hasOwn(ACTIVITY_LABELS, activity.code)) return '';
  const label = friendlyActivityLabel(activity, job);
  return activity.count > 1 ? `${label} ×${activity.count}` : label;
}

function renderCreationActivity(job, pages, section = $('#creation-activity'), list = $('#activity-list')){
  section.hidden = !job || (section.id === 'creation-activity' && submittingCreation);
  if (section.hidden) {
    list.replaceChildren();
    return;
  }
  const entries = Array.isArray(job.activity) ? job.activity.filter(item => Object.hasOwn(ACTIVITY_LABELS, item.code)) : [];
  if (!entries.length) {
    entries.push({code:'starting', at:job.created});
    if (pages.length) entries.push({code:'slide_ready', pages:pages.length});
    if (job.artifacts?.pptx) entries.push({code:'exported'});
    const finished = { done:'completed', failed:'failed', cancelled:'cancelled' }[job.state];
    if (finished) entries.push({code:finished, at:job.updated});
    if (job.state === 'preparing') {
      const preparing = job.stage?.split(' · 已运行')[0];
      if (preparing) entries.push({message:preparing});
    }
  }
  const limit = section.classList.contains('production-timeline') ? 24 : 12;
  const elements = entries.slice(-limit).reverse().map((entry, i) => {
    let label = friendlyActivityLabel(entry, job);
    if (entry.count > 1) label += ` ×${entry.count}`;
    const stamp = Number.isFinite(entry.at) ? activityTime.format(entry.at * 1000) : '';
    return `<li${i === 0 ? ' class="activity-latest"' : ''}><span>${htmlText(label)}</span>${stamp ? `<time>${stamp}</time>` : ''}</li>`;
  }).join('');
  if (list.innerHTML !== elements) list.innerHTML = elements;
}

function thinkingDetail(job){
  const measured = job.engineTiming?.thinkingSeconds;
  if (Number.isFinite(measured)) return '思考中 ' + clockDuration(measured + Math.max(0, Date.now()/1000 - (job.updated || Date.now()/1000)));
  if (job.milestones?.agent_started && !job.milestones?.agent_finished && job.updated && Date.now()/1000 - job.updated > 10)
    return '正在持续处理当前阶段';
  return '';
}

const jobPptxPreviews = new Map();

function jobPptxSourcePath(job){
  if (!job || !['beautify', 'edit', 'extract'].includes(job.mode)) return '';
  const first = Array.isArray(job.sources) ? job.sources[0] : '';
  return typeof first === 'string' && /\.pptx$/i.test(first) ? first : '';
}

function ensureJobSourcePreview(job){
  const path = jobPptxSourcePath(job);
  if (!path) return null;
  const homeCached = sourcePreviews.get(path);
  if (homeCached?.pageCount && !homeCached.error) {
    const entry = { status: 'ready', pageCount: homeCached.pageCount };
    jobPptxPreviews.set(path, entry);
    return entry;
  }
  const existing = jobPptxPreviews.get(path);
  if (existing) return existing;
  const pending = { status: 'loading', pageCount: 0 };
  jobPptxPreviews.set(path, pending);
  api(uploadPreviewUrl(path)).then(data => {
    const count = Number(data?.pageCount) || 0;
    jobPptxPreviews.set(path, count > 0 ? { status: 'ready', pageCount: count } : { status: 'error', pageCount: 0 });
    if (!$('#view-production').hidden && productionJob) renderProduction();
    if (!$('#view-conversation').hidden && creation?.drawerOpen) renderCreationPreview();
  }).catch(() => {
    jobPptxPreviews.set(path, { status: 'error', pageCount: 0 });
  });
  return pending;
}

function productionPlannedOutline(job){
  if (!job) return [];
  const raw = Array.isArray(job.plannedOutline) && job.plannedOutline.length
    ? job.plannedOutline
    : (Array.isArray(job.qualityOutline) ? job.qualityOutline : []);
  const items = [];
  for (let i = 0; i < raw.length && items.length < 60; i++) {
    const entry = raw[i];
    if (typeof entry === 'string') {
      const title = entry.trim().slice(0, 48);
      if (title) items.push({ page: items.length + 1, title, layout: '' });
      continue;
    }
    if (!entry || typeof entry !== 'object') continue;
    const title = String(entry.title || entry.heading || entry.topic || '').replace(/\s+/g, ' ').trim().slice(0, 48);
    const layout = String(entry.layout || entry.type || '').replace(/\s+/g, ' ').trim().slice(0, 24);
    const pageNum = Number.isInteger(entry.page) && entry.page >= 1 ? entry.page : items.length + 1;
    items.push({ page: pageNum, title, layout });
  }
  return items;
}

function productionExpectedPages(job, pages = []){
  const pptxInfo = ensureJobSourcePreview(job);
  return Math.max(
    Number(job?.targetPages) || 0,
    Number(job?.plannedPages) || 0,
    Array.isArray(job?.plannedOutline) ? job.plannedOutline.length : 0,
    Array.isArray(job?.qualityOutline) ? job.qualityOutline.length : 0,
    job?.mode === 'image' && Array.isArray(job?.sources) ? job.sources.length : 0,
    pptxInfo?.status === 'ready' ? pptxInfo.pageCount : 0
  );
}

function productionKnownTotal(job, pages){
  const planned = productionExpectedPages(job, pages);
  if (planned > 0) return Math.max(planned, pages.length);
  if (job?.state === 'done') return pages.length;
  return 0;
}

function formatStagePageBadge(index, pages, knownTotal, fallbackLabel){
  if (knownTotal > 0) return `第 ${index + 1} / ${knownTotal} 页`;
  if (pages.length > 0) return `第 ${index + 1} 页（已生成 ${pages.length} 页）`;
  return fallbackLabel;
}

function productionSourceUrl(job, index){
  if (!job) return '';
  if (job.mode === 'image' && job.id && Array.isArray(job.sources) && job.sources[index]) {
    return '/api/jobs/' + encodeURIComponent(job.id) + '/source-page/' + index;
  }
  const pptxPath = jobPptxSourcePath(job);
  if (pptxPath) {
    const info = ensureJobSourcePreview(job);
    if (info?.status === 'ready' && index >= 0 && index < info.pageCount) {
      return uploadPreviewUrl(pptxPath, index + 1);
    }
  }
  return '';
}

function productionCompareLabels(job){
  const kind = effectiveJobKind(job);
  if (kind === 'image') return { rebuilt: '重建稿', source: '原图对照', chipReady: '可编辑重建稿', chipSource: '原图对照', chipWorking: '原图解析与重建中' };
  if (kind === 'beautify') return { rebuilt: '美化稿', source: '原稿对照', chipReady: '美化后成品', chipSource: '原稿对照', chipWorking: '原稿解析与美化中' };
  if (kind === 'edit') return { rebuilt: '修改稿', source: '原稿对照', chipReady: '修改后成品', chipSource: '原稿对照', chipWorking: '原稿载入与修改中' };
  if (kind === 'extract') return { rebuilt: '模板预览', source: '参考原稿', chipReady: '模板已就绪', chipSource: '参考原稿', chipWorking: '正在从原稿提炼模板' };
  return { rebuilt: '成品稿', source: '原稿对照', chipReady: '已生成页面', chipSource: '原稿对照', chipWorking: '生成中' };
}

function productionMilestone(job, pages){
  const marks = job?.milestones || {};
  const kind = effectiveJobKind(job);
  const planned = productionExpectedPages(job, pages);
  const knownTotal = productionKnownTotal(job, pages);
  const countText = knownTotal > 0 ? ` ${pages.length}/${knownTotal}` : pages.length ? ` 已出 ${pages.length} 页` : '';
  const reviewLabel = job?.reviewPendingPages?.length ? '待复核' : job?.options?.visualReview ? '视觉巡检' : '版式检查';
  const labelsByKind = {
    image: ['原图解析', '去字与分层', '逐页重建' + countText, '版式检查', '封装导出'],
    doc: ['解析文档', '提炼大纲', '逐页绘制' + countText, reviewLabel, '封装导出'],
    beautify: ['解析原稿', '视觉方案', '逐页美化' + countText, '还原核对', '封装导出'],
    edit: ['导入原稿', '定位修改', '局部编辑' + countText, '整稿核对', '封装导出'],
    extract: ['解析原稿', '提炼风格', '构建模板', '规范校验', '入库发布'],
    narration: ['读取讲稿', '切分旁白', '语音合成', '音画同步', '封装导出'],
    redo: ['载入页面', '定向修改', '页面重绘', '版式核对', '重新导出'],
    dialog: ['整理需求', '方案规划', '逐页绘制' + countText, reviewLabel, '封装导出'],
  };
  const labels = labelsByKind[kind] || labelsByKind.dialog;
  const latestCode = job?.activity?.filter(item => ACTIVITY_LABELS[item.code]).at(-1)?.code;
  const slidesComplete = pages.length > 0 && (marks.all_slides_ready || (planned > 0 && pages.length >= planned));
  let index = 0;
  if (kind === 'extract') {
    if (marks.agent_started || marks.sources_ready) index = 1;
    if (latestCode === 'writing' || latestCode === 'designing' || marks.designing) index = 2;
    if (marks.checking || latestCode === 'checking') index = 3;
    if (job?.state === 'done' || marks.completed) index = 4;
    return {labels, index};
  }
  if (kind === 'narration') {
    if (marks.agent_started) index = 1;
    if (marks.narration || latestCode === 'narration') index = 2;
    if (marks.exporting || latestCode === 'exporting') index = 3;
    if (marks.exported || job?.state === 'done') index = 4;
    return {labels, index};
  }
  if (marks.agent_started || marks.outline_ready || marks.sources_ready) index = 1;
  if (pages.length > 0 || marks.designing) index = 2;
  if (pages.length > 0 && (
      (slidesComplete && (marks.checking || marks.visual_review || marks.repairing || latestCode === 'checking' || latestCode === 'visual_review' || latestCode === 'repairing'))
      || (job?.state === 'exporting' && !marks.exporting && !marks.exported)
  )) index = 3;
  if (marks.authoring_ready || marks.narration || marks.exporting || marks.exported || job?.state === 'done') index = 4;
  return {labels, index};
}

function productionProgressPercent(job, pages){
  if (!job) return 4;
  if (job.state === 'done') return 100;
  if (job.state === 'queued') return 2;
  const kind = effectiveJobKind(job);
  const {index} = productionMilestone(job, pages);
  const acts = new Set((job.activity || []).map(item => item.code));
  if (kind === 'extract') {
    return [10, 32, 62, 86, 100][index] || 20;
  }
  if (kind === 'narration') {
    return [12, 28, 64, 88, 100][index] || 20;
  }
  if (kind === 'redo') {
    if (acts.has('exporting') || acts.has('exported') || job.state === 'exporting') return 92;
    if (acts.has('visual_review') || acts.has('checking') || acts.has('image_review')) return 82;
    if (acts.has('designing')) return 64;
    if (acts.has('image_gen') || acts.has('image_search')) return 42;
    if (acts.has('agent_started')) return 24;
    return 12;
  }
  if (index === 0) return acts.has('converting') || acts.has('fetching') ? 10 : 6;
  if (index === 1) {
    let pct = 14;
    if (acts.has('reading') || acts.has('image_review')) pct += 6;
    if (acts.has('image_layers') || acts.has('outline_ready') || acts.has('template_ready')) pct += 8;
    if (acts.has('image_gen') || acts.has('ocr') || acts.has('writing')) pct += 8;
    const steps = Number(job.engineTiming?.steps) || 0;
    pct += Math.min(6, Math.floor(steps / 6));
    const received = job.activity?.find(a => a.code === 'draft_received')?.received;
    const total = productionKnownTotal(job, pages);
    if (Number.isInteger(received) && received > 0 && total > 0) {
      pct = Math.max(pct, 14 + Math.round(24 * received / total));
    }
    return Math.min(38, pct);
  }
  if (index === 2) {
    const knownTotal = productionKnownTotal(job, pages);
    return knownTotal > 0
      ? Math.round(42 + Math.min(1, pages.length / knownTotal) * 40)
      : Math.round(42 + 34 * (1 - Math.exp(-pages.length / 6)));
  }
  if (index === 3) return acts.has('repairing') ? 92 : 88;
  return 96;
}

function productionHeadline(job, pages){
  if (job.state === 'queued') return job.queuePosition ? `排队中 · 第 ${job.queuePosition} 位` : '等待开始制作';
  const kind = effectiveJobKind(job);
  if (job.state === 'done') {
    if (kind === 'extract') return '模板提炼已完成，已加入模板广场';
    if (kind === 'redo' && Number.isInteger(job.redoPage)) {
      return `第 ${job.redoPage + 1} 页重做已完成，其余页面原样保留`;
    }
    return reviewPendingText(job) ? 'PPTX 已生成 · 待复核' : '制作已完成，可预览与下载';
  }
  if (job.state === 'failed') return job.stage?.split(' · 已运行')[0] || '制作未完成';
  if (job.state === 'cancelled') return '制作已取消';
  if (job.state === 'stopping') return '正在停止制作…';
  const knownTotal = productionKnownTotal(job, pages);
  const drawingCount = knownTotal > 0
    ? `（已完成 ${pages.length} / ${knownTotal} 页）`
    : pages.length > 0 ? `（已生成 ${pages.length} 页）` : '';
  const {index} = productionMilestone(job, pages);
  const latestCode = job.activity?.filter(item => ACTIVITY_LABELS[item.code]).at(-1)?.code;
  if (kind === 'image') {
    if (index === 0) return '正在解析上传的原图并提取文字';
    if (index === 1) {
      if (latestCode === 'image_gen') return '正在擦除原图文字并生成干净底图';
      if (latestCode === 'image_layers') return '正在拆分画面图层并校验配准';
      if (latestCode === 'ocr') return '正在逐页校对原图可编辑文字';
      return '正在分析原图结构并准备分层素材';
    }
    if (index === 2) return `正在逐页重建可编辑幻灯片${drawingCount}`;
    if (index === 3) return latestCode === 'repairing' ? '正在定向修正验收细节' : '正在检查全部页面排版与还原度';
    return '正在封装原生可编辑 PPTX 并执行验收';
  }
  if (kind === 'beautify') {
    return [
      '正在解析原稿 PPTX 的文字与结构',
      '正在制定视觉升级方案与版式体系',
      `正在逐页美化重绘${drawingCount}`,
      '正在核对原文完整度与排版规范',
      '正在封装美化后的可编辑 PPTX'
    ][index] || '正在美化原稿幻灯片';
  }
  if (kind === 'edit') {
    return [
      '正在导入原稿 PPTX 页面',
      '正在定位需修改的页面与元素',
      '正在执行原生页面精准修改',
      '正在核对整稿保留范围与修改效果',
      '正在封装修改后的 PPTX'
    ][index] || '正在修改原稿幻灯片';
  }
  if (kind === 'doc') {
    return [
      '正在解析上传文档与参考资料',
      '正在提炼演示大纲与逐页结构',
      `正在逐页绘制幻灯片${drawingCount}`,
      '正在检查页面排版与视觉规范',
      '正在封装原生可编辑 PPTX'
    ][index] || '正在根据文档制作幻灯片';
  }
  if (kind === 'extract') {
    return [
      '正在解析参考 PPTX 的版式与母版',
      '正在提炼配色、字体与组件风格',
      '正在生成可复用模板工作区',
      '正在校验模板结构与预览效果',
      '模板已入库，即将完成'
    ][index] || '正在提炼模板';
  }
  if (kind === 'narration') {
    return ['正在读取演讲备注', '正在切分逐页旁白', '正在合成 AI 旁白语音', '正在同步音画并封装', '即将完成导出'][index] || '正在合成旁白';
  }
  if (kind === 'redo') {
    const targetNum = Number.isInteger(job.redoPage) ? job.redoPage + 1 : null;
    const targetTag = targetNum ? `第 ${targetNum} 页` : '当前页面';
    const others = Math.max(0, (knownTotal || pages.length) - 1);
    const keepNote = others > 0 ? `（其余 ${others} 页保持不变）` : '';
    return [
      `正在载入整稿，定位${targetTag}`,
      `正在为${targetTag}规划结构与配图${keepNote}`,
      `正在重绘${targetTag}${keepNote}`,
      `正在核对${targetTag}版式与一致性`,
      `正在将${targetTag}写回 PPTX`
    ][index] || `正在重做${targetTag}${keepNote}`;
  }
  if (index === 2) return `正在逐页绘制幻灯片${drawingCount}`;
  const raw = job.stage?.split(' · 已运行')[0] || '正在制作幻灯片';
  return raw.replace(/\s*·\s*已处理\s*\d+\s*步$/, '');
}

function drawMilestones(container, job, pages){
  const {labels, index} = productionMilestone(job, pages);
  const content = labels.map((label, i) =>
    `<li${i < index || job.state === 'done' ? ' class="past"' : i === index ? ' aria-current="step"' : ''}>${htmlText(label)}</li>`).join('');
  if (container.innerHTML !== content) container.innerHTML = content;
}

function milestonePlaceholder(job, pages){
  if (job.state === 'queued') return '任务已进入队列，马上开始处理。';
  if (TERMINAL_STATES.has(job.state)) return effectiveJobKind(job) === 'extract' && job.state === 'done'
    ? '模板提炼已完成，可前往模板广场浏览和使用。' : '暂无可预览页面。';
  const kind = effectiveJobKind(job);
  const {index} = productionMilestone(job, pages);
  if (kind === 'image') {
    return [
      '正在归一化原图并扫描页面文字…',
      '正在擦除原图文字并拆分独立图层，完成后立即逐页生成可编辑页面…',
      '正在重建当前页的可编辑排版与矢量元素…',
      '正在核对整稿排版与还原度…',
      '正在封装并校验最终 PPTX…'
    ][index] || '正在处理中…';
  }
  if (kind === 'beautify') {
    return [
      '正在解析原稿文字、数据与配图…',
      '正在规划升级版配色与版式，保持原文 1:1 不变…',
      '正在逐页重绘美化当前页面…',
      '正在核对原文保留与视觉排版…',
      '正在封装美化后的 PPTX…'
    ][index] || '正在美化中…';
  }
  if (kind === 'edit') {
    return ['正在载入原稿页面…', '正在分析修改位置…', '正在精准修改目标页面…', '正在核对整稿与保留页…', '正在封装导出…'][index] || '正在修改中…';
  }
  if (kind === 'extract') {
    return ['正在解析参考 PPTX…', '正在提炼品牌配色与字体规范…', '正在构建可复用模板文件…', '正在校验模板规范…', '正在发布到模板广场…'][index] || '正在提炼模板…';
  }
  if (kind === 'doc') {
    return ['正在解析文档与网页资料…', '正在提炼核心要点与分页大纲…', '正在绘制第 1 张幻灯片…', '正在核对页面排版…', '正在封装导出 PPTX…'][index] || '正在制作中…';
  }
  return ['正在准备参考资料与画布…', '正在梳理内容与逐页版式…', '正在绘制第 1 张幻灯片…', '正在核对页面排版…', '正在封装导出 PPTX…'][index] || '正在处理中…';
}

let productionJob = null;

let productionPage = null;

let productionCompareMode = 'rebuilt';

let productionFilmstripKey = '';

let productionLastPageCount = 0;

function openProduction(id){
  if (!/^[A-Za-z0-9_]+$/.test(id || '')) return false;
  productionJob = {id, state:'queued'};
  productionPage = null;
  productionCompareMode = 'rebuilt';
  productionFilmstripKey = '';
  productionLastPageCount = 0;
  go('production', '制作进度');
  renderProduction();
  trackJob(id);
  tracking.get(id)?.check();
  return true;
}

function updateProduction(job){
  if (job.id !== productionJob?.id || (job.updated && job.updated < productionJob.updated)) return;
  const prevCount = productionLastPageCount;
  const nextCount = (job.pages || []).length;
  const kind = effectiveJobKind(job);
  productionJob = job;
  if (kind === 'redo' && Number.isInteger(job.redoPage)) {
    if (productionPage === null) productionPage = job.redoPage;
  } else if (nextCount > prevCount && (productionPage === null || productionPage === prevCount - 1)) {
    // Auto-follow newly generated pages unless the user explicitly pinned an earlier page.
    productionPage = nextCount - 1;
  }
  productionLastPageCount = nextCount;
  if (!$('#view-production').hidden) renderProduction();
}

function currentStageIndex(job, pages, pinned){
  const totalSlots = Math.max(pages.length, productionExpectedPages(job, pages));
  if (!totalSlots) return 0;
  if (pinned !== null) return Math.max(0, Math.min(pinned, totalSlots - 1));
  if (effectiveJobKind(job) === 'redo' && Number.isInteger(job?.redoPage)) {
    return Math.max(0, Math.min(job.redoPage, totalSlots - 1));
  }
  return pages.length ? pages.length - 1 : 0;
}

function currentProductionIndex(job, pages){
  return currentStageIndex(job, pages, productionPage);
}

function activeCreationOutputJob(){
  return creation?.job?.agentPhase === 'produce' ? creation.job : creation?.output;
}

function renderProductionLightbox(){
  const dialog = $('#production-lightbox');
  if (!dialog || !dialog.open) return;
  const isCreation = previewState.lightboxOwner === 'creation';
  const job = isCreation ? activeCreationOutputJob() : productionJob;
  if (!job) return;
  const pages = job.pages || [];
  const totalSlots = Math.max(pages.length, productionExpectedPages(job, pages));
  const knownTotal = productionKnownTotal(job, pages);
  const index = currentStageIndex(job, pages, isCreation ? previewState.creationPage : productionPage);
  const compareMode = isCreation ? previewState.creationCompareMode : productionCompareMode;
  const labels = productionCompareLabels(job);
  const hasRebuilt = Boolean(pages[index]);
  const sourceUrl = productionSourceUrl(job, index);
  const showSource = !hasRebuilt || (compareMode === 'source' && Boolean(sourceUrl));
  const url = showSource ? sourceUrl : workSlideUrl(pages[index], job.previewVersions);
  const pageLabel = knownTotal > 0 ? `第 ${index + 1} / ${knownTotal} 页` : `第 ${index + 1} 页`;
  $('#production-lightbox-title').textContent = `${pageLabel} · ${showSource ? labels.source : labels.rebuilt}`;
  const cmp = $('#production-lightbox-compare');
  cmp.hidden = !(hasRebuilt && sourceUrl);
  $('#production-lb-rebuilt').textContent = labels.rebuilt;
  $('#production-lb-source').textContent = labels.source;
  $('#production-lb-rebuilt').setAttribute('aria-pressed', String(!showSource));
  $('#production-lb-source').setAttribute('aria-pressed', String(showSource));
  $('#production-lb-prev').disabled = index <= 0;
  $('#production-lb-next').disabled = index >= totalSlots - 1;
  const img = $('#production-lightbox-img');
  if (url && img.getAttribute('src') !== url) img.src = url;
}

function renderFilmstrip(strip, job, pages, index, totalSlots, busy, lastKey){
  strip.hidden = totalSlots <= 1;
  if (totalSlots <= 1) return lastKey;
  const kind = effectiveJobKind(job);
  const keyParts = [job.id, job.state, index, totalSlots, pages.length, job.redoPage ?? ''];
  for (let i = 0; i < totalSlots; i++) {
    keyParts.push(pages[i] ? workSlideUrl(pages[i], job.previewVersions) : productionSourceUrl(job, i));
  }
  const nextKey = keyParts.join('|');
  if (nextKey === lastKey) return lastKey;
  const pendingLabel = kind === 'image' ? '重建中' : kind === 'beautify' ? '美化中' : kind === 'extract' ? '参考页' : '生成中';
  const redoIdx = kind === 'redo' && Number.isInteger(job.redoPage) ? job.redoPage : -1;
  const items = [];
  for (let i = 0; i < totalSlots; i++) {
    const ready = Boolean(pages[i]);
    const thumbUrl = ready ? workSlideUrl(pages[i], job.previewVersions) : productionSourceUrl(job, i);
    const num = String(i + 1).padStart(2, '0');
    let tag;
    let isPending = !ready;
    if (redoIdx >= 0) {
      if (i === redoIdx) {
        tag = busy ? '重做中' : (job.state === 'done' ? '已重做' : '未完成');
        isPending = busy;
      } else {
        tag = '保持不变';
        isPending = false;
      }
    } else {
      tag = ready ? '已生成' : (busy || kind === 'extract' ? pendingLabel : '未完成');
    }
    const media = thumbUrl
      ? `<img src="${htmlText(thumbUrl)}" alt="第 ${i + 1} 页缩略图" loading="lazy">`
      : `<div class="film-thumb-skel"></div>`;
    items.push(
      `<button type="button" class="film-thumb${isPending ? ' pending' : ''}" data-slide-index="${i}"`
      + `${i === index ? ' aria-current="true"' : ''}>`
      + `${media}<span class="film-thumb-num">${num}</span><span class="film-thumb-tag">${tag}</span></button>`
    );
  }
  strip.innerHTML = items.join('');
  return nextKey;
}

const DEFAULT_STAGE_PALETTE = {
  key: 'studio', label: '智能匹配', bg: '#faf9fe', surface: '#ffffff',
  ink: '#151226', muted: '#6b6384', primary: '#6b4ef5', accent: '#1d4ed8',
  third: '#0f766e', rule: '#e4dff2', radius: 10, dark: false
};

const STAGE_PALETTES = {
  platinum: { label: '白金战略', bg: '#f4f7fb', surface: '#ffffff', ink: '#0f1e36', muted: '#4a5e7a', primary: '#1d4ed8', accent: '#b45309', third: '#0f766e', rule: '#cfdceb', radius: 10, dark: false },
  obsidian: { label: '深空流光', bg: '#0c1322', surface: '#162238', ink: '#f4f8ff', muted: '#a8bbd6', primary: '#60a5fa', accent: '#2dd4bf', third: '#4ade80', rule: '#334a6e', radius: 12, dark: true },
  editorial: { label: '商业杂志', bg: '#faf4eb', surface: '#fffdf8', ink: '#261915', muted: '#685046', primary: '#8b2e22', accent: '#b45309', third: '#2e664c', rule: '#decbb7', radius: 8, dark: false },
  analytics: { label: '精密数据', bg: '#f1f6f8', surface: '#ffffff', ink: '#102832', muted: '#45626d', primary: '#0f5c73', accent: '#c2571a', third: '#157a66', rule: '#c8dce3', radius: 8, dark: false },
  clarity: { label: '清晰实操', bg: '#f5f7fc', surface: '#ffffff', ink: '#181b32', muted: '#525875', primary: '#4338ca', accent: '#0d9488', third: '#b45309', rule: '#d6dcf0', radius: 12, dark: false },
  'swiss-minimal': { label: '瑞士网格', bg: '#f7f8fa', surface: '#ffffff', ink: '#111827', muted: '#4b5563', primary: '#1d4ed8', accent: '#dc2626', third: '#0f766e', rule: '#d1d5db', radius: 4, dark: false },
  'soft-rounded': { label: '柔和圆角', bg: '#f5f7fc', surface: '#ffffff', ink: '#162033', muted: '#50607a', primary: '#3b5bdb', accent: '#0ca678', third: '#6b4ef5', rule: '#d4dff2', radius: 14, dark: false },
  glassmorphism: { label: '毛玻璃流光', bg: '#0f172a', surface: '#17223b', ink: '#f8fafc', muted: '#94a3b8', primary: '#818cf8', accent: '#22d3ee', third: '#34d399', rule: '#334469', radius: 14, dark: true },
  'dark-tech': { label: '深色科技', bg: '#0c1322', surface: '#162238', ink: '#f4f8ff', muted: '#a8bbd6', primary: '#60a5fa', accent: '#2dd4bf', third: '#4ade80', rule: '#334a6e', radius: 12, dark: true },
  blueprint: { label: '工程蓝图', bg: '#0d1f3c', surface: '#132b50', ink: '#f0f7ff', muted: '#9bc0e8', primary: '#38bdf8', accent: '#f59e0b', third: '#34d399', rule: '#2d538a', radius: 5, dark: true },
  'photo-editorial': { label: '画报叙事', bg: '#f8f8f7', surface: '#ffffff', ink: '#141413', muted: '#575752', primary: '#1f2937', accent: '#b45309', third: '#15803d', rule: '#d8d8d2', radius: 6, dark: false },
  'data-journalism': { label: '数据新闻', bg: '#f7f6f2', surface: '#ffffff', ink: '#19232d', muted: '#4f5d6b', primary: '#0d5c75', accent: '#c83e2b', third: '#1b7a5e', rule: '#cfcbc0', radius: 5, dark: false },
  brutalist: { label: '粗野报纸', bg: '#f4f2ec', surface: '#ffffff', ink: '#111111', muted: '#4a4a46', primary: '#111111', accent: '#dc2626', third: '#15803d', rule: '#27272a', radius: 3, dark: false },
  memphis: { label: '孟菲斯几何', bg: '#fbf9f5', surface: '#ffffff', ink: '#1a1726', muted: '#544e6b', primary: '#5b21b6', accent: '#e11d48', third: '#059669', rule: '#d5ceea', radius: 12, dark: false },
  zine: { label: '独立印刷志', bg: '#f7f5ee', surface: '#ffffff', ink: '#16161a', muted: '#52505a', primary: '#1d4ed8', accent: '#e11d48', third: '#0f766e', rule: '#d0c9b6', radius: 5, dark: false },
  'vintage-poster': { label: '复古海报', bg: '#f7efe0', surface: '#fffbf2', ink: '#231b16', muted: '#5e4d42', primary: '#b93822', accent: '#1f5e63', third: '#2d6a4f', rule: '#d4c0a1', radius: 6, dark: false },
  'paper-cut': { label: '立体剪纸', bg: '#faf5f0', surface: '#ffffff', ink: '#261c18', muted: '#695850', primary: '#c2410c', accent: '#0f766e', third: '#15803d', rule: '#e0d0c0', radius: 14, dark: false },
  'sketch-notes': { label: '手绘笔记', bg: '#fdfbf5', surface: '#ffffff', ink: '#23211d', muted: '#5e584d', primary: '#2b579a', accent: '#d97706', third: '#15803d', rule: '#ddd4be', radius: 12, dark: false },
  'ink-notes': { label: '纸墨手记', bg: '#faf8f2', surface: '#fffdf9', ink: '#18181b', muted: '#52525b', primary: '#1f2937', accent: '#c2410c', third: '#166534', rule: '#d6cfc0', radius: 10, dark: false },
  chalkboard: { label: '黑板课堂', bg: '#1a2421', surface: '#22302b', ink: '#f5f3eb', muted: '#b5c2bc', primary: '#f2c94c', accent: '#6fcf97', third: '#eb5757', rule: '#42564e', radius: 10, dark: true },
  'ink-wash': { label: '东方水墨', bg: '#f7f6f1', surface: '#fffdf9', ink: '#1c1f22', muted: '#5a6065', primary: '#2c4a52', accent: '#b93a2b', third: '#2f6652', rule: '#d4cfc1', radius: 8, dark: false },
  'pixel-art': { label: '像素极客', bg: '#121629', surface: '#1b223d', ink: '#fffffe', muted: '#b8c1ec', primary: '#eebbc3', accent: '#38bdf8', third: '#4ade80', rule: '#394673', radius: 3, dark: true },
};

const LAYOUT_META = {
  'cover-image': { label: '图文封面', glyph: 'cover' },
  'cover-hero': { label: '封面', glyph: 'cover' },
  section: { label: '篇章页', glyph: 'section' },
  pillars: { label: '多柱论证', glyph: 'pillars' },
  evidence: { label: '论据流', glyph: 'pillars' },
  comparison: { label: '双栏对比', glyph: 'compare' },
  foundation: { label: '支撑架构', glyph: 'pillars' },
  lanes: { label: '双泳道', glyph: 'timeline' },
  stack: { label: '架构栈', glyph: 'table' },
  flywheel: { label: '闭环模型', glyph: 'visual' },
  roadmap: { label: '路线图', glyph: 'timeline' },
  chart: { label: '数据图表', glyph: 'chart' },
  metrics: { label: '核心指标', glyph: 'metrics' },
  quadrant: { label: '象限矩阵', glyph: 'compare' },
  table: { label: '数据表格', glyph: 'table' },
  case: { label: '实证案例', glyph: 'pillars' },
  funnel: { label: '转化漏斗', glyph: 'chart' },
  visual: { label: '大图叙事', glyph: 'visual' },
  actions: { label: '行动决议', glyph: 'actions' },
};

const FALLBACK_STORYBOARD_SLOTS = [
  { label: '封面', glyph: 'cover' },
  { label: '核心指标', glyph: 'metrics' },
  { label: '数据洞察', glyph: 'chart' },
  { label: '双栏对比', glyph: 'compare' },
  { label: '架构拆解', glyph: 'pillars' },
  { label: '推进路线', glyph: 'timeline' },
  { label: '实证案例', glyph: 'visual' },
  { label: '行动建议', glyph: 'actions' },
];

function resolveStagePalette(job){
  const styleId = job?.options?.visualStyle;
  if (styleId && styleId !== 'auto' && Object.hasOwn(STAGE_PALETTES, styleId)) {
    return { key: styleId, ...STAGE_PALETTES[styleId] };
  }
  const themeId = job?.options?.theme || job?.theme;
  if (themeId && Object.hasOwn(STAGE_PALETTES, themeId)) {
    return { key: themeId, ...STAGE_PALETTES[themeId] };
  }
  return DEFAULT_STAGE_PALETTE;
}

function resolveLayoutMeta(rawLayout, pageIdx, total){
  const key = String(rawLayout || '').trim().toLowerCase();
  if (key && Object.hasOwn(LAYOUT_META, key)) return LAYOUT_META[key];
  if (key) {
    if (/cover|封面|hero|title/.test(key)) return { label: '封面', glyph: 'cover' };
    if (/section|divider|章节|过渡|目录/.test(key)) return { label: '篇章页', glyph: 'section' };
    if (/chart|graph|funnel|趋势|图表|漏斗/.test(key)) return { label: '数据图表', glyph: 'chart' };
    if (/metric|kpi|指标|看板/.test(key)) return { label: '核心指标', glyph: 'metrics' };
    if (/compar|vs|contrast|对比|矩阵|quadrant/.test(key)) return { label: '双栏对比', glyph: 'compare' };
    if (/road|time|step|lane|flow|流程|路线|排期/.test(key)) return { label: '路线图', glyph: 'timeline' };
    if (/table|grid|表格|架构|stack/.test(key)) return { label: '结构表格', glyph: 'table' };
    if (/visual|image|photo|图文|大图/.test(key)) return { label: '图文叙事', glyph: 'visual' };
    if (/action|end|summary|总结|行动|建议/.test(key)) return { label: '行动建议', glyph: 'actions' };
    if (/anchor|detail|pillar|card|要点|论证/.test(key)) return { label: '多柱论证', glyph: 'pillars' };
  }
  if (pageIdx === 0) return FALLBACK_STORYBOARD_SLOTS[0];
  if (total > 2 && pageIdx === total - 1) return FALLBACK_STORYBOARD_SLOTS[7];
  return FALLBACK_STORYBOARD_SLOTS[(pageIdx % (FALLBACK_STORYBOARD_SLOTS.length - 2)) + 1];
}

function resolveDraftScene(job, pages, index, outline, knownTotal){
  const kind = effectiveJobKind(job);
  if (kind === 'redo') return 'drafting';
  if (kind === 'extract' || kind === 'narration') return 'distill';
  if (pages.length > 0 && index >= pages.length) return 'drafting';
  const { index: stepIdx } = productionMilestone(job, pages);
  const latestCode = job?.activity?.filter(item => ACTIVITY_LABELS[item.code]).at(-1)?.code || '';
  if (stepIdx >= 2 || ['designing', 'image_gen', 'image_search', 'checking', 'visual_review', 'repairing'].includes(latestCode)) {
    return 'drafting';
  }
  const hasPlanSignal = outline.length > 0
    || knownTotal > 0
    || Boolean(job?.milestones?.outline_ready || job?.milestones?.template_ready)
    || ['outline', 'outline_ready', 'writing', 'template_ready'].includes(latestCode);
  if (hasPlanSignal && stepIdx >= 1) return 'storyboard';
  if (outline.length > 0 || knownTotal > 0) return 'storyboard';
  return 'distill';
}

function stageCanvasWhisper(job, pages, index, scene, outline, knownTotal){
  if (job.state === 'queued') return '任务已排入制作队列，即将铺开画布';
  const kind = effectiveJobKind(job);
  const latestCode = job?.activity?.filter(item => ACTIVITY_LABELS[item.code]).at(-1)?.code || '';
  if (kind === 'extract') return '正在从参考原稿提炼配色、字体与版式规范';
  if (kind === 'narration') return '正在同步逐页讲稿与 AI 旁白语音';
  if (kind === 'redo') {
    const targetNum = Number.isInteger(job.redoPage) ? job.redoPage + 1 : index + 1;
    if (latestCode === 'image_gen' || latestCode === 'image_search') return `正在为第 ${targetNum} 页准备主题配图`;
    if (latestCode === 'checking' || latestCode === 'visual_review') return `正在校准第 ${targetNum} 页版式与整稿一致性`;
    return `正在精绘重做第 ${targetNum} 页，其余页面保持不变`;
  }
  if (latestCode === 'draft_received' && !pages.length) return '草稿校验并排版后，这里会显示页面预览';
  if (scene === 'distill') {
    const hasSources = Boolean((job.sources && job.sources.length) || (job.urls && job.urls.length));
    if (latestCode === 'searching' || latestCode === 'fetching') return '正在核验参考资料与事实依据，构思核心论点';
    if (latestCode === 'template') return '正在对齐模板视觉规范，确立封面基调';
    return hasSources ? '正在提炼资料核心论点，确立封面与视觉基调' : '正在理解演示主题与受众，确立封面与视觉基调';
  }
  if (scene === 'storyboard') {
    if (knownTotal > 0) return `正在编排 ${knownTotal} 页叙事节奏与版式分工`;
    return '正在构思整稿叙事骨架与逐页版式分工';
  }
  const pageNum = index + 1;
  if (latestCode === 'image_gen') return `正在为第 ${pageNum} 页绘制主题配图与视觉构图`;
  if (latestCode === 'image_search') return `正在为第 ${pageNum} 页甄选契合主题的视觉素材`;
  if (latestCode === 'checking' || latestCode === 'visual_review' || latestCode === 'repairing') {
    return `正在校准第 ${pageNum} 页文字层级与版式平衡`;
  }
  if (pages.length > 0 && index >= pages.length) {
    return `正在排期精绘第 ${pageNum} 页版式`;
  }
  const slotTitle = (outline.find(o => o.page === pageNum) || outline[index])?.title;
  if (slotTitle) return `正在精绘第 ${pageNum} 页：${slotTitle}`;
  return `正在精绘第 ${pageNum} 页版式与视觉元素`;
}

function sourceBadgeInfo(job){
  const badges = [];
  const sources = Array.isArray(job?.sources) ? job.sources : [];
  const names = job?.sourceNames || {};
  for (const src of sources.slice(0, 2)) {
    const rawName = String(names[src] || src || '').split('/').pop() || '文档';
    const ext = (rawName.match(/\.([a-z0-9]+)$/i)?.[1] || '').toUpperCase();
    const tag = ext === 'PDF' ? 'PDF'
      : /^(PPT|PPTX)$/.test(ext) ? 'PPT'
      : /^(DOC|DOCX)$/.test(ext) ? 'DOC'
      : /^(XLS|XLSX|CSV)$/.test(ext) ? '表'
      : /^(PNG|JPG|JPEG|WEBP)$/.test(ext) ? '图' : '文';
    badges.push({ tag, kind: tag === '表' ? 'data' : 'doc' });
  }
  const urls = Array.isArray(job?.urls) ? job.urls : [];
  if (badges.length < 2 && urls.length) {
    badges.push({ tag: 'WEB', kind: 'web' });
  }
  if (!badges.length) {
    badges.push({ tag: '需求', kind: 'doc' });
    badges.push({ tag: '风格', kind: 'data' });
  } else if (badges.length === 1) {
    badges.push({ tag: '结构', kind: 'data' });
  }
  return badges;
}

function miniGlyphHtml(glyph){
  if (glyph === 'metrics' || glyph === 'pillars') {
    return '<div class="sdc-g-cols3"><span></span><span></span><span></span></div>';
  }
  if (glyph === 'chart') {
    return '<div class="sdc-g-bars"><i style="height:45%"></i><i style="height:72%"></i><i style="height:95%"></i><i style="height:60%"></i></div>';
  }
  if (glyph === 'compare') {
    return '<div class="sdc-g-cols2"><span></span><span></span></div>';
  }
  if (glyph === 'timeline') {
    return '<div class="sdc-g-flow"><i></i><i></i><i></i></div>';
  }
  if (glyph === 'table') {
    return '<div class="sdc-g-rows"><span></span><span></span><span></span></div>';
  }
  if (glyph === 'visual') {
    return '<div class="sdc-g-split"><span></span><span class="is-img"></span></div>';
  }
  if (glyph === 'section') {
    return '<div class="sdc-g-center"><span></span><i></i></div>';
  }
  if (glyph === 'actions') {
    return '<div class="sdc-g-rows is-check"><span></span><span></span></div>';
  }
  return '<div class="sdc-g-cover"><span></span><i></i></div>';
}

function buildDistillHtml(job, palette, ratioText){
  const kind = effectiveJobKind(job);
  const title = (job.title || '演示文稿构思').trim();
  const tagText = kind === 'extract' ? '模板提炼'
    : kind === 'narration' ? '旁白同步'
    : `${palette.label} · ${ratioText}`;
  const srcBadges = sourceBadgeInfo(job);

  const srcCardsHtml = srcBadges.map(item => `
    <div class="sdc-src-card">
      <div class="sdc-src-head">
        <span class="sdc-src-ico is-${item.kind}">${htmlText(item.tag)}</span>
        <span class="sdc-line is-short"></span>
      </div>
      ${item.kind === 'data'
        ? '<div class="sdc-src-grid"><span></span><span></span><span></span></div>'
        : '<div class="sdc-line"></div><div class="sdc-line is-mid"></div>'}
    </div>
  `).join('');

  const bodyVisual = kind === 'narration'
    ? '<div class="sdc-wave" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i><i></i></div>'
    : kind === 'extract'
      ? '<div class="sdc-token-row"><span></span><span></span><span></span></div>'
      : '<div class="sdc-cover-foot"><span></span><span></span><span></span></div>';

  return `
    <div class="sdc-stage-inner sdc-distill">
      <div class="sdc-sources" aria-hidden="true">${srcCardsHtml}</div>
      <svg class="sdc-connector" viewBox="0 0 32 72" fill="none" aria-hidden="true">
        <path class="sdc-flow-path" d="M2 18 C 16 18, 16 36, 29 36" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
        <path class="sdc-flow-path" d="M2 54 C 16 54, 16 36, 29 36" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
        <circle cx="28" cy="36" r="2.4" fill="currentColor"/>
      </svg>
      <div class="sdc-frame sdc-frame-cover">
        <span class="sdc-crop tl"></span><span class="sdc-crop tr"></span>
        <span class="sdc-crop bl"></span><span class="sdc-crop br"></span>
        <div class="sdc-artboard">
          <div class="sdc-sweep" aria-hidden="true"></div>
          <div class="sdc-art-top">
            <span class="sdc-art-tag">${htmlText(tagText)}</span>
            <span class="sdc-swatches" aria-hidden="true">
              <i style="background:var(--sdc-primary)"></i>
              <i style="background:var(--sdc-accent)"></i>
              <i style="background:var(--sdc-third)"></i>
            </span>
          </div>
          <div class="sdc-art-hero">
            <div class="sdc-art-title">${htmlText(title)}</div>
            <div class="sdc-line is-sub"></div>
          </div>
          ${bodyVisual}
        </div>
      </div>
    </div>
  `;
}

function buildStoryboardHtml(job, pages, outline, knownTotal, compact){
  const effectiveCount = knownTotal > 0 ? knownTotal : (outline.length > 0 ? outline.length : 6);
  const maxVisible = compact ? 6 : 8;
  const hasOverflow = effectiveCount > maxVisible;
  const shownSlides = hasOverflow ? maxVisible - 1 : effectiveCount;
  const cols = compact ? 3 : (effectiveCount <= 4 ? 2 : effectiveCount <= 6 ? 3 : 4);
  const focusIdx = Math.min(pages.length, Math.max(0, shownSlides - 1));

  const cards = [];
  for (let i = 0; i < shownSlides; i++) {
    const item = outline[i];
    const meta = resolveLayoutMeta(item?.layout, i, effectiveCount);
    const done = i < pages.length;
    const focus = !done && i === focusIdx;
    const num = String(item?.page || (i + 1)).padStart(2, '0');
    const titleHtml = item?.title
      ? `<div class="sdc-sb-title">${htmlText(item.title)}</div>`
      : '<div class="sdc-sb-skel"></div>';
    cards.push(`
      <div class="sdc-sb-card${done ? ' is-done' : focus ? ' is-focus' : item?.title ? ' is-planned' : ''}" style="--stagger:${i}">
        <div class="sdc-sb-top">
          <span class="sdc-sb-num">${num}</span>
          <span class="sdc-sb-role">${htmlText(focus ? '构思中' : meta.label)}</span>
        </div>
        <div class="sdc-sb-glyph" aria-hidden="true">${miniGlyphHtml(meta.glyph)}</div>
        ${titleHtml}
      </div>
    `);
  }
  if (hasOverflow) {
    const more = effectiveCount - shownSlides;
    cards.push(`
      <div class="sdc-sb-card is-more">
        <strong class="sdc-sb-more-num">+${more} 页</strong>
        <span class="sdc-sb-more-sub">共规划 ${effectiveCount} 页</span>
      </div>
    `);
  }

  return `
    <div class="sdc-stage-inner sdc-storyboard">
      <div class="sdc-sb-grid" style="--sdc-cols:${cols}" data-planned-total="${knownTotal}">
        ${cards.join('')}
      </div>
    </div>
  `;
}

function buildDraftingHtml(job, pages, index, outline, knownTotal){
  const pageNum = index + 1;
  const item = outline.find(o => o.page === pageNum) || outline[index];
  const meta = resolveLayoutMeta(item?.layout, index, Math.max(knownTotal, pageNum));
  const latestCode = job?.activity?.filter(a => ACTIVITY_LABELS[a.code]).at(-1)?.code || '';
  const isImageTask = latestCode === 'image_gen' || latestCode === 'image_search'
    || meta.glyph === 'visual' || item?.layout === 'cover-image';
  const isCover = index === 0 && !isImageTask && meta.glyph === 'cover';
  const slideTitle = item?.title || (index === 0 ? (job.title || '封面版式精绘') : `第 ${pageNum} 页 · ${meta.label}`);
  const rightCaption = latestCode === 'image_gen' ? 'AI 配图渲染中'
    : latestCode === 'image_search' ? '精选图库匹配中'
    : isImageTask ? '视觉主图构图区' : '原生图表与版式区';

  const isCompare = !isImageTask && meta.glyph === 'compare';
  const isPillars = !isImageTask && (meta.glyph === 'pillars' || meta.glyph === 'metrics');
  const draftContentHtml = isCompare
    ? `
      <div class="sdc-draft-body is-compare">
        <div class="sdc-draft-card">
          <div class="sdc-draft-zone-head"><span>方案维度 A</span><i aria-hidden="true"></i></div>
          <div class="sdc-draft-card-lines"><div class="sdc-line"></div><div class="sdc-line is-mid"></div><div class="sdc-line is-short"></div></div>
        </div>
        <div class="sdc-draft-card is-alt">
          <div class="sdc-draft-zone-head"><span>方案维度 B</span><i aria-hidden="true"></i></div>
          <div class="sdc-draft-card-lines"><div class="sdc-line"></div><div class="sdc-line is-mid"></div><div class="sdc-line is-short"></div></div>
        </div>
      </div>
    `
    : isPillars
      ? `
        <div class="sdc-draft-body is-pillars">
          <div class="sdc-draft-card"><span class="sdc-draft-accent"></span><div class="sdc-draft-card-lines"><div class="sdc-line"></div><div class="sdc-line is-mid"></div></div></div>
          <div class="sdc-draft-card"><span class="sdc-draft-accent" style="background:var(--sdc-accent)"></span><div class="sdc-draft-card-lines"><div class="sdc-line"></div><div class="sdc-line is-mid"></div></div></div>
          <div class="sdc-draft-card"><span class="sdc-draft-accent" style="background:var(--sdc-third)"></span><div class="sdc-draft-card-lines"><div class="sdc-line"></div><div class="sdc-line is-mid"></div></div></div>
        </div>
      `
      : `
        <div class="sdc-draft-body">
          <div class="sdc-draft-col-left">
            <div class="sdc-draft-box">
              <span class="sdc-draft-accent"></span>
              <div class="sdc-line"></div>
              <div class="sdc-line is-mid"></div>
            </div>
            <div class="sdc-draft-box">
              <div class="sdc-line is-short"></div>
              <div class="sdc-line"></div>
            </div>
          </div>
          <div class="sdc-draft-col-right${isImageTask ? ' is-visual' : ''}">
            <div class="sdc-draft-zone-head">
              <span>${htmlText(rightCaption)}</span>
              <i aria-hidden="true"></i>
            </div>
            ${isImageTask
              ? '<div class="sdc-visual-frame" aria-hidden="true"><div class="sdc-visual-orb"></div><div class="sdc-visual-mountain"></div></div>'
              : '<div class="sdc-draft-bars" aria-hidden="true"><i class="sdc-draft-bar" style="--h:52%"></i><i class="sdc-draft-bar" style="--h:78%"></i><i class="sdc-draft-bar" style="--h:96%"></i><i class="sdc-draft-bar is-accent" style="--h:68%"></i></div>'}
            <div class="sdc-draft-axis" aria-hidden="true"></div>
          </div>
        </div>
      `;

  const bodyHtml = isCover
    ? `
      <div class="sdc-draft-cover">
        <div class="sdc-dc-left">
          <span class="sdc-dc-kicker">COVER · P${String(pageNum).padStart(2, '0')}</span>
          <div class="sdc-dc-title">${htmlText(slideTitle)}</div>
          <div class="sdc-line is-mid"></div>
        </div>
        <div class="sdc-dc-right">
          <div class="sdc-dc-card"></div>
          <div class="sdc-dc-card is-sm"></div>
        </div>
      </div>
    `
    : `
      <div class="sdc-draft-head">
        <div class="sdc-draft-head-copy">
          <div class="sdc-draft-title">${htmlText(slideTitle)}</div>
          <div class="sdc-line is-short"></div>
        </div>
        <span class="sdc-draft-pill">P${String(pageNum).padStart(2, '0')}</span>
      </div>
      ${draftContentHtml}
    `;

  return `
    <div class="sdc-stage-inner sdc-drafting">
      <div class="sdc-frame sdc-frame-draft">
        <span class="sdc-crop tl"></span><span class="sdc-crop tr"></span>
        <span class="sdc-crop bl"></span><span class="sdc-crop br"></span>
        <div class="sdc-artboard sdc-artboard-draft">
          <div class="sdc-guide-h" aria-hidden="true"></div>
          <div class="sdc-guide-v" aria-hidden="true"></div>
          <div class="sdc-sweep" aria-hidden="true"></div>
          ${bodyHtml}
        </div>
      </div>
    </div>
  `;
}

function renderStageLiveBoard(board, job, pages, { compact = false, index = 0 } = {}) {
  if (!board || !job) return;
  const palette = resolveStagePalette(job);
  const outline = productionPlannedOutline(job);
  const knownTotal = productionKnownTotal(job, pages);
  const scene = resolveDraftScene(job, pages, index, outline, knownTotal);
  const whisper = stageCanvasWhisper(job, pages, index, scene, outline, knownTotal);
  const ratioText = CANVAS_TEXT[job.ratio] || '16:9';
  const latestCode = job?.activity?.filter(a => ACTIVITY_LABELS[a.code]).at(-1)?.code || '';
  const visualMode = (latestCode === 'image_gen' || latestCode === 'image_search') ? latestCode : '';
  const outlineKey = outline.slice(0, 12).map(o => `${o.page}:${o.title}:${o.layout}`).join('|');
  const structureKey = [
    job.id, scene, palette.key, job.title || '', ratioText, knownTotal,
    pages.length, index, compact ? '1' : '0', effectiveJobKind(job),
    (job.sources || []).length, (job.urls || []).length, visualMode, outlineKey,
  ].join('||');

  board.dataset.scene = scene;
  board.dataset.plannedCount = String(knownTotal);
  board.classList.toggle('is-compact', compact);
  board.classList.toggle('is-dark', Boolean(palette.dark));
  board.style.setProperty('--sdc-bg', palette.bg);
  board.style.setProperty('--sdc-surface', palette.surface);
  board.style.setProperty('--sdc-ink', palette.ink);
  board.style.setProperty('--sdc-muted', palette.muted);
  board.style.setProperty('--sdc-primary', palette.primary);
  board.style.setProperty('--sdc-accent', palette.accent);
  board.style.setProperty('--sdc-third', palette.third);
  board.style.setProperty('--sdc-rule', palette.rule);
  board.style.setProperty('--sdc-radius', `${palette.radius}px`);

  if (board.dataset.structureKey === structureKey) {
    const whisperEl = board.querySelector('.sdc-whisper-text');
    if (whisperEl && whisperEl.textContent !== whisper) whisperEl.textContent = whisper;
    return;
  }
  board.dataset.structureKey = structureKey;

  const sceneHtml = scene === 'storyboard'
    ? buildStoryboardHtml(job, pages, outline, knownTotal, compact)
    : scene === 'drafting'
      ? buildDraftingHtml(job, pages, index, outline, knownTotal)
      : buildDistillHtml(job, palette, ratioText);

  board.innerHTML = `
    <div class="sdc-dots" aria-hidden="true"></div>
    ${sceneHtml}
    <div class="sdc-whisper">
      <span class="sdc-pulse" aria-hidden="true"></span>
      <span class="sdc-whisper-text">${htmlText(whisper)}</span>
    </div>
  `;
}

function renderStageLiveDock(dock, job, pages, index, onJumpLatest) {
  if (!dock || !job) return false;
  const latestIdx = Math.max(0, pages.length - 1);
  const behindLatest = pages.length > 1 && index < latestIdx;
  if (!behindLatest) {
    dock.hidden = true;
    dock.dataset.toastKey = '';
    return false;
  }
  const key = `${job.id}:${latestIdx}`;
  dock.hidden = false;
  if (dock.dataset.toastKey !== key) {
    dock.dataset.toastKey = key;
    dock.innerHTML = `
      <button type="button" class="sat-btn" data-jump-latest="1">
        <span class="sat-dot" aria-hidden="true"></span>
        <span>第 ${latestIdx + 1} 页已生成 · 查看 →</span>
      </button>
    `;
  }
  const jumpBtn = dock.querySelector('[data-jump-latest]');
  if (jumpBtn && typeof onJumpLatest === 'function') {
    jumpBtn.onclick = ev => {
      ev.stopPropagation();
      onJumpLatest(latestIdx);
    };
  }
  return true;
}

function renderProduction(){
  const job = productionJob;
  if (!job) return;
  const pages = job.pages || [];
  const busy = !TERMINAL_STATES.has(job.state);
  const kind = effectiveJobKind(job);
  const planned = productionExpectedPages(job, pages);
  const totalSlots = Math.max(pages.length, planned);
  const knownTotal = productionKnownTotal(job, pages);
  const index = currentProductionIndex(job, pages);
  const labels = productionCompareLabels(job);

  $('#production-title').textContent = job.title || '制作进度';
  $('#production-status').dataset.busy = String(busy);
  drawMilestones($('#production-milestones'), job, pages);
  $('#production-stage').textContent = productionHeadline(job, pages);

  const pct = productionProgressPercent(job, pages);
  $('#production-progress-pct').textContent = job.state === 'failed' ? '未完成' : job.state === 'cancelled' ? '已取消' : `${pct}%`;
  $('#production-progress-bar').style.width = `${Math.max(4, pct)}%`;

  $('#production-time').textContent = job.created
    ? (busy ? '已耗时 ' : '总用时 ') + clockDuration((busy ? Date.now()/1000 : job.finishedAt || job.updated) - job.created) : '';
  const activity = job.activity?.filter(item => ACTIVITY_LABELS[item.code]).at(-1);
  const redoTarget = kind === 'redo' && Number.isInteger(job.redoPage) ? job.redoPage : null;
  let pageCountSummary = '';
  if (redoTarget !== null) {
    pageCountSummary = `仅重做第 ${redoTarget + 1} / ${Math.max(totalSlots, 1)} 页 · 其余页面原样保留`;
  } else if (kind !== 'extract') {
    if (knownTotal > 0) {
      pageCountSummary = job.state === 'done'
        ? `共 ${knownTotal} 页`
        : `计划共 ${knownTotal} 页 · 已完成 ${pages.length} 页`;
    } else if (pages.length > 0) {
      pageCountSummary = busy ? `已生成 ${pages.length} 页 · 总页数自动规划中` : `已完成 ${pages.length} 页`;
    }
  }
  $('#production-detail').textContent = job.error
    ? productionError(job)
    : reviewPendingText(job) || [
        thinkingDetail(job),
        activity && !['draft_received', 'drafting'].includes(activity.code) ? '当前步骤：' + friendlyActivityLabel(activity, job) : '',
        pageCountSummary
      ].filter(Boolean).join(' · ');

  const report = $('#production-review');
  if (report.dataset.job !== job.id || report.dataset.state !== job.state) {
    report.dataset.job = job.id;
    report.dataset.state = job.state;
    report.innerHTML = job.state === 'done' ? reviewText(job.universalAuthoring?.review, true) : '';
    report.hidden = !report.innerHTML;
  }
  report.onclick = event => {
    const jump = event.target.closest('[data-jump]');
    if (!jump) return;
    const number = Number(jump.dataset.jump);
    if (number > 0 && number <= pages.length) {
      productionPage = number - 1;
      productionCompareMode = 'rebuilt';
      renderProduction();
      $('#production-filmstrip').scrollIntoView({block:'nearest'});
    }
  };

  const timelineBadge = $('#production-timeline-badge');
  timelineBadge.textContent = busy ? '实时追踪中' : job.state === 'done' ? '全部完成' : job.state === 'failed' ? '已中断' : '已结束';
  renderCreationActivity(job, pages, $('#production-activity').parentElement, $('#production-activity'));

  const hasRebuilt = Boolean(pages[index]);
  const sourceUrl = productionSourceUrl(job, index);
  const canCompare = hasRebuilt && Boolean(sourceUrl);
  if (!canCompare && productionCompareMode === 'source' && hasRebuilt) productionCompareMode = 'rebuilt';
  const showSource = (!hasRebuilt && Boolean(sourceUrl) && job.state !== 'queued')
    || (canCompare && productionCompareMode === 'source');

  const pageBadge = formatStagePageBadge(index, pages, knownTotal, '幻灯片预览舞台');
  $('#production-stage-page').textContent = pageBadge;
  const chip = $('#production-stage-chip');
  if (redoTarget !== null && index === redoTarget && busy) {
    chip.textContent = '重做本页中';
    chip.dataset.kind = 'working';
  } else if (redoTarget !== null && index !== redoTarget) {
    chip.textContent = '原样保留';
    chip.dataset.kind = 'ready';
  } else if (hasRebuilt && !showSource) {
    chip.textContent = redoTarget !== null && index === redoTarget && job.state === 'done' ? '已重做' : labels.chipReady;
    chip.dataset.kind = 'ready';
  } else if (showSource && hasRebuilt) {
    chip.textContent = labels.chipSource;
    chip.dataset.kind = 'source';
  } else if (showSource && busy) {
    chip.textContent = labels.chipWorking;
    chip.dataset.kind = 'working';
  } else if (showSource && kind === 'extract' && job.state === 'done') {
    chip.textContent = labels.chipReady;
    chip.dataset.kind = 'ready';
  } else if (busy) {
    chip.textContent = '生成中';
    chip.dataset.kind = 'working';
  } else {
    chip.textContent = job.state === 'failed' ? '未完成' : '暂无预览';
    chip.dataset.kind = '';
  }

  const compareBox = $('#production-compare');
  compareBox.hidden = !canCompare;
  if (canCompare) {
    $('#production-mode-rebuilt').textContent = labels.rebuilt;
    $('#production-mode-source').textContent = labels.source;
    $('#production-mode-rebuilt').setAttribute('aria-pressed', String(productionCompareMode !== 'source'));
    $('#production-mode-source').setAttribute('aria-pressed', String(productionCompareMode === 'source'));
  }

  const image = $('#production-slide');
  const liveBoard = $('#production-live-board');
  const liveDock = $('#production-live-dock');
  const scanOverlay = $('#production-scan-overlay');
  const placeholder = $('#production-placeholder');
  const displayUrl = showSource ? sourceUrl : (hasRebuilt ? workSlideUrl(pages[index], job.previewVersions) : '');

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
    image.classList.toggle('is-source-working', !hasRebuilt && busy);
    image.alt = showSource ? `第 ${index + 1} 页原稿` : `第 ${index + 1} 页预览`;
    liveBoard.hidden = !(loadFailed && busy);
    if (loadFailed && busy) renderStageLiveBoard(liveBoard, job, pages, { index });
    scanOverlay.hidden = !(!hasRebuilt && busy && !loadFailed);
    $('#production-scan-text').textContent = milestonePlaceholder(job, pages);
    if (hasRebuilt && busy && !loadFailed) {
      renderStageLiveDock(liveDock, job, pages, index, nextIdx => {
        productionPage = nextIdx;
        renderProduction();
      });
    } else {
      liveDock.hidden = true;
    }
    placeholder.hidden = !(loadFailed && !busy);
    if (loadFailed && !busy) placeholder.textContent = milestonePlaceholder(job, pages);
    $('#production-zoom').hidden = loadFailed;
  } else {
    image.hidden = true;
    image.removeAttribute('src');
    scanOverlay.hidden = true;
    liveDock.hidden = true;
    liveBoard.hidden = !busy;
    if (busy) {
      renderStageLiveBoard(liveBoard, job, pages, { index });
      placeholder.hidden = true;
    } else {
      placeholder.hidden = false;
      placeholder.textContent = milestonePlaceholder(job, pages);
    }
    $('#production-zoom').hidden = true;
  }

  const canStep = totalSlots > 1;
  $('#production-stage-prev').disabled = !canStep || index <= 0;
  $('#production-stage-next').disabled = !canStep || index >= totalSlots - 1;
  $('#production-nav').hidden = !canStep;
  if (canStep) {
    $('#production-page').textContent = pageBadge;
    $('#production-prev').disabled = index <= 0;
    $('#production-next').disabled = index >= totalSlots - 1;
  }

  productionFilmstripKey = renderFilmstrip($('#production-filmstrip'), job, pages, index, totalSlots, busy, productionFilmstripKey);

  const pptx = job.artifacts?.pptx;
  $('#production-download').hidden = !pptx;
  bindDraftCopy($('#production-copy-draft'), job, renderBlueprint, openProduction);
  $('#production-download').textContent = reviewPendingText(job) ? '下载待复核 PPTX' : '下载 PPTX';
  if (pptx) $('#production-download').href = workDownloadUrl(pptx);
  $('#production-preview').hidden = !(pptx && pages.length);
  $('#production-open-templates').hidden = !(kind === 'extract' && job.state === 'done');
  $('#production-stop').hidden = !job.actions?.includes('cancel');
  const retry = $('#production-retry');
  retry.hidden = !job.actions?.includes('retry');
  retry.textContent = retryLabel(job, '重试制作');
  if (previewState.lightboxOwner === 'production') renderProductionLightbox();
}

function stepProductionPage(delta){
  const isCreation = previewState.lightboxOwner === 'creation' && $('#production-lightbox')?.open;
  const job = isCreation ? activeCreationOutputJob() : productionJob;
  if (!job) return;
  const pages = job.pages || [];
  const totalSlots = Math.max(pages.length, productionExpectedPages(job, pages));
  if (totalSlots <= 1) return;
  const cur = currentStageIndex(job, pages, isCreation ? previewState.creationPage : productionPage);
  const next = Math.max(0, Math.min(cur + delta, totalSlots - 1));
  if (isCreation) {
    previewState.creationPage = next;
    renderCreationPreview();
  } else {
    productionPage = next;
    renderProduction();
  }
}

function mountProduction(){
  $('#production-slide').onerror = () => {
    const img = $('#production-slide');
    const src = img.getAttribute('src');
    if (src) img.dataset.failedUrl = src;
    img.hidden = true;
    $('#production-scan-overlay').hidden = true;
    $('#production-live-dock').hidden = true;
    $('#production-zoom').hidden = true;
    if (productionJob && !TERMINAL_STATES.has(productionJob.state)) {
      const board = $('#production-live-board');
      const pages = productionJob.pages || [];
      board.hidden = false;
      renderStageLiveBoard(board, productionJob, pages, { index: currentProductionIndex(productionJob, pages) });
      $('#production-placeholder').hidden = true;
    } else if (productionJob) {
      $('#production-live-board').hidden = true;
      $('#production-placeholder').hidden = false;
      $('#production-placeholder').textContent = '这页预览暂时无法加载，可切换其他页或下载 PPTX 查看。';
    }
  };
  $('#production-tasks').onclick = () => go('tasks', '我的任务');
  $('#production-open-templates').onclick = async () => {
    await loadCatalogs();
    renderTemplates();
    go('templates', '模板广场');
  };
  $('#production-prev').onclick = () => { previewState.lightboxOwner = 'production'; stepProductionPage(-1); };
  $('#production-next').onclick = () => { previewState.lightboxOwner = 'production'; stepProductionPage(1); };
  $('#production-stage-prev').onclick = () => { previewState.lightboxOwner = 'production'; stepProductionPage(-1); };
  $('#production-stage-next').onclick = () => { previewState.lightboxOwner = 'production'; stepProductionPage(1); };
  $('#production-lb-prev').onclick = () => stepProductionPage(-1);
  $('#production-lb-next').onclick = () => stepProductionPage(1);
  $('#production-filmstrip').onclick = event => {
    const btn = event.target.closest('.film-thumb');
    if (!btn) return;
    const idx = Number(btn.dataset.slideIndex);
    if (Number.isInteger(idx)) {
      productionPage = idx;
      renderProduction();
    }
  };
  $('#production-mode-rebuilt').onclick = () => { productionCompareMode = 'rebuilt'; renderProduction(); };
  $('#production-mode-source').onclick = () => { productionCompareMode = 'source'; renderProduction(); };
  $('#production-lb-rebuilt').onclick = () => {
    if (previewState.lightboxOwner === 'creation') { previewState.creationCompareMode = 'rebuilt'; renderCreationPreview(); }
    else { productionCompareMode = 'rebuilt'; renderProduction(); }
  };
  $('#production-lb-source').onclick = () => {
    if (previewState.lightboxOwner === 'creation') { previewState.creationCompareMode = 'source'; renderCreationPreview(); }
    else { productionCompareMode = 'source'; renderProduction(); }
  };
  $('#production-zoom').onclick = () => {
    previewState.lightboxOwner = 'production';
    const dialog = $('#production-lightbox');
    if (!dialog) return;
    if (!dialog.open) dialog.showModal();
    renderProductionLightbox();
  };
  $('#production-lb-close').onclick = () => $('#production-lightbox')?.close();
  $('#production-lightbox').onclick = event => { if (event.target === event.currentTarget) event.currentTarget.close(); };
  document.addEventListener('keydown', event => {
    const lb = $('#production-lightbox');
    const lbOpen = Boolean(lb?.open);
    if (!lbOpen) {
      if ($('#view-production').hidden) return;
      const otherDialog = document.querySelector('dialog[open]');
      if (otherDialog && otherDialog !== lb) return;
    }
    if (event.target && /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName)) return;
    if (event.key === 'ArrowLeft') stepProductionPage(-1);
    else if (event.key === 'ArrowRight') stepProductionPage(1);
  });
  $('#production-stop').onclick = async event => {
    if (!productionJob?.id) return;
    const button = event.currentTarget;
    button.disabled = true;
    try { await api('/api/jobs/' + encodeURIComponent(productionJob.id) + '/cancel', 'POST'); }
    catch (error) { toast(error.message); }
    finally { button.disabled = false; }
  };
  $('#production-retry').onclick = async event => {
    if (!productionJob?.id) return;
    const button = event.currentTarget;
    const jobId = productionJob.id;
    button.disabled = true;
    try {
      const job = await api('/api/jobs/' + encodeURIComponent(jobId) + '/retry', 'POST');
      if (productionJob?.id === jobId) openProduction(job.id);
    } catch (error) { toast(error.message); }
    finally { button.disabled = false; }
  };
  $('#production-preview').onclick = () => {
    if (!productionJob?.project) return;
    openCurrentWork(productionJob.project, productionPage ?? 0).catch(error => toast(error.message));
  };
  $('#production-download').addEventListener('click', () => {
    if (productionJob) markRead(productionJob.id, productionJob.state === 'done');
  });
}

export {
  ACTIVITY_LABELS,
  activeCreationOutputJob,
  currentStageIndex,
  drawMilestones,
  formatStagePageBadge,
  latestLiveActivity,
  milestonePlaceholder,
  mountProduction,
  openProduction,
  productionCompareLabels,
  productionExpectedPages,
  productionHeadline,
  productionJob,
  productionKnownTotal,
  productionProgressPercent,
  productionSourceUrl,
  renderCreationActivity,
  renderFilmstrip,
  renderProduction,
  renderProductionLightbox,
  renderStageLiveBoard,
  renderStageLiveDock,
  thinkingDetail,
  updateProduction,
};

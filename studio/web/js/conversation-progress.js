// Use recorded engine actions. A timer alone cannot establish that a step finished.
import { $ } from './utils.js';

const steps = {
  goal: ['理解主题资料', '提炼核心目标', '匹配受众风格', '整理目标确认卡'],
  design: ['核对材料证据', '构思视觉方向', '编排逐页方案', '生成方案确认卡'],
  revise: ['理解修改要求', '定位调整页面', '重排修订方案', '整理修订确认卡'],
  produce: ['准备画布素材', '逐页绘制页面', '版式视觉巡检', '封装原生 PPTX'],
};

const messages = {
  goal: [
    ['解析需求中', '正在梳理主题、资料和演示场景…'],
    ['提炼目标中', '正在提炼受众、沟通目的和核心观点…'],
    ['匹配风格中', '正在结合受众和场景选择合适的表达方式…'],
    ['整理确认卡', '正在整理本次演示的制作目标…'],
  ],
  design: [
    ['核对材料中', '正在对照制作目标，梳理可用资料和论据…'],
    ['构思视觉中', '正在构思适合受众的配色和视觉方向…'],
    ['编排大纲中', '正在安排逐页观点、支撑材料和图表…'],
    ['整理方案卡', '正在整理逐页方案，供你确认…'],
  ],
  revise: [
    ['理解反馈中', '正在梳理你提出的修改要求…'],
    ['定位改动中', '正在定位需要调整的页面和关联内容…'],
    ['重排方案中', '正在调整页面顺序、内容和版式…'],
    ['整理修订卡', '正在汇总这轮改动，供你确认…'],
  ],
};

function currentStep(phase, job, action){
  if (!job || job.state === 'queued') return 0;
  const marks = job.milestones || {};
  if (phase === 'produce') {
    if (marks.exporting || marks.exported || ['authoring_ready', 'exporting', 'exported', 'narration'].includes(action)) return 3;
    if (['checking', 'visual_review', 'visual_review_deferred', 'repairing', 'repair_started',
         'repair_finished', 'review_registered', 'compiled_review_started', 'compiled_review_finished'].includes(action)) return 2;
    if (marks.authoring_ready || marks.narration) return 3;
    if (marks.checking || marks.visual_review || marks.compiled_review_started) return 2;
    if (job.pages?.length || marks.designing || marks.draft_received ||
        ['drafting', 'draft_received', 'designing', 'slide_ready', 'image_gen', 'image_search'].includes(action)) return 1;
    return 0;
  }
  if (['reading', 'converting', 'searching', 'fetching', 'ocr'].includes(action)) return 0;
  if (phase === 'goal') {
    if (action === 'writing' || marks.agent_finished) return 3;
    if (action === 'template' || marks.template_ready) return 2;
    return marks.agent_started || marks.sources_ready || action === 'sources_ready' ? 1 : 0;
  }
  if (action === 'outline_ready' || marks.outline_ready || marks.agent_finished) return 3;
  if (marks.draft_received || ['outline', 'writing', 'drafting', 'draft_received'].includes(action)) return 2;
  return marks.research_ready || marks.template_ready || ['research_ready', 'template', 'template_ready'].includes(action) ? 1 : 0;
}

function thinkingText(phase, job, action, step){
  if (!job) return ['提交中', '正在提交你的制作要求…'];
  if (job.state === 'queued') return ['排队中', '正在等待策划任务开始…'];
  if (action === 'searching') return ['检索中', '正在检索公开资料…'];
  if (action === 'fetching') return ['阅读来源中', '正在读取网页原文…'];
  if (['converting', 'reading', 'ocr'].includes(action)) return ['研读资料中', '正在读取材料，整理关键信息…'];
  return messages[phase][step];
}

function setText(element, value){
  if (element.textContent !== value) element.textContent = value;
}

export function mountConversationProgress(avatar){
  const card = $('#creation-live-thinking');
  if (!card) return;  // An already open page may predate the progress card.
  card.querySelector('.thinking-avatar-wrap').innerHTML = avatar;
  card.querySelector('[data-focus-composer]').onclick = () => {
    const input = $('#creation-input');
    input.focus({preventScroll:true});
    input.scrollIntoView({block:'nearest'});
  };
}

export function renderConversationProgress(phase, job, busy){
  const trail = $('#process-live-trail');
  const card = $('#creation-live-thinking');
  if (!card || !trail) return;
  const visible = busy && job?.state !== 'stopping' && Object.hasOwn(steps, phase);
  const showCard = visible && phase !== 'produce';
  const showNew = card.hidden && showCard;
  if (!showCard && card.contains(document.activeElement)) $('#creation-input').focus({preventScroll:true});
  if (card.hidden === showCard) card.hidden = !showCard;
  if (trail.hidden === visible) trail.hidden = !visible;
  if (!visible) return;

  const action = Array.isArray(job?.activity) ? job.activity.at(-1)?.code : '';
  const current = currentStep(phase, job, action);
  // Keep nodes (including the focused button) alive across SSE updates and clock ticks.
  const receiving = phase === 'produce' && current === 1 &&
    ['drafting', 'draft_received'].includes(action) && !job?.pages?.length;
  const key = phase + '-' + current + (receiving ? '-draft' : '');
  if (trail.dataset.step !== key) {
    trail.dataset.step = key;
    trail.querySelectorAll('.plt-step').forEach((item, i) => {
      const state = i < current ? 'done' : i === current ? 'active' : 'todo';
      item.className = 'plt-step is-' + state;
      if (i === current) item.setAttribute('aria-current', 'step');
      else item.removeAttribute('aria-current');
      const label = receiving && i === current ? '接收逐页草稿' : steps[phase][i];
      setText(item.querySelector('.plt-label'), label);
    });
  }
  if (!showCard) return;
  const [tag, line] = thinkingText(phase, job, action, current);
  setText(card.querySelector('.turn-role-tag'), tag);
  setText(card.querySelector('.thinking-line'), line);
  if (card.dataset.phase !== phase) {
    card.dataset.phase = phase;
    card.querySelector('.thinking-goal-grid').hidden = phase !== 'goal';
    card.querySelector('.thinking-blueprint').hidden = phase === 'goal';
  }
  if (showNew) {
    const thread = card.closest('.thread-messages');
    thread.scrollTop = thread.scrollHeight;
  }
}

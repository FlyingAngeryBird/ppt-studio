// Keep private excerpts in the active DOM only, outside the persisted conversation.
import { api } from './api.js';
import { $, htmlText as h } from './utils.js';

const kinds = { fact:'事实', inference:'推断', forecast:'预测', recommendation:'建议' };
const angles = { primary:'原始资料', comparison:'对照', counter:'反例' };

function source(ref, row) {
  let link = h(row.source);
  if (/^https?:\/\//i.test(row.url || '')) {
    link = `<a href="${h(row.url)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">${link}</a>`;
  }
  const label = [angles[row.angle], row.publisher, row.period, row.scope,
    row.retrieved && '查阅于 ' + row.retrieved].filter(Boolean).join(' · ');
  return `<figure><figcaption><b>${h(ref)}</b> ${link}</figcaption>
    <div>${h(label)}</div><blockquote>${h(row.excerpt)}</blockquote>
    ${row.claim !== row.excerpt ? '<div>事实摘要　' + h(row.claim) + '</div>' : ''}
    ${row.conflict ? '<div class="research-gap">分歧　' + h(row.conflict) + '</div>' : ''}</figure>`;
}

function render(data, done, automatic) {
  const pending = data.pending || [];
  const facts = Object.entries(data.evidence);
  const items = Object.entries(data.questions).map(([key, question]) => {
    const a = data.analyses?.[key];
    const excluded = data.excluded?.[key];
    const rows = facts.filter(([,row]) => row.q === key);
    const pages = (data.pages || []).filter(page => page.questions.includes(key));
    const state = excluded ? '已排除' : a ? kinds[a.kind] : automatic
      ? (pages.length ? '已引用' : rows.length ? '已核实' : done ? '未采用' : '核对中')
      : done ? '待补' : '核对中';
    const lines = a ? [['判断', a.finding], ['依据', a.reason + '（' + a.refs.join('、') + '）'],
      ['其他解释', a.alternative], ['限制', a.limit], ['分歧处理', a.resolution], ['建议', a.action]]
      : [[excluded ? '排除理由' : '影响', excluded || question.impact]];
    const failures = (data.failed || []).filter(item => item.q === key);
    const fields = lines.filter(([,value]) => value).map(([title, value]) =>
      `<dt>${title}</dt><dd>${h(value)}</dd>`).join('');
    return `<details data-question="${h(key)}">
      <summary><span class="${!a && !excluded && (!automatic || pending.includes(key)) ? 'research-gap' : ''}">${h(state)}</span>　${h(question.question)}
        ${question.critical ? '<em>关键</em>' : ''}</summary>
      <dl>${fields}</dl>
      ${failures.length ? '<div>有 ' + failures.length + ' 次检索或读取未成功，已保留其他结果。</div>' : ''}
      ${rows.map(([ref,row]) => source(ref, row)).join('')}
      ${pages.map(p => `<div class="research-page">第 ${h(p.page)} 页　${h(p.title)}${p.notes ? '<br>讲述要点　' + h(p.notes) : ''}</div>`).join('')}
    </details>`;
  });
  const usedPages = (data.pages || []).filter(page => page.refs.length).length;
  const prompt = automatic && data.pages?.length
    ? (usedPages ? `已将引用资料关联到 ${usedPages} 页。` : '本方案没有单独登记的页面引用。')
    : pending.length
    ? (done ? '请补充原始资料和统计口径' : '正在核对') + '　' + pending.map(k => data.questions[k].question).join('、')
    : data.story ? '请核对逐页方案和引用，再确认制作。' : done ? '请按对话中的提示继续补充。' : '正在整理逐页依据。';
  const requirements = data.requirements?.length ? `<div class="research-page"><strong>本次要求</strong>
    <ul>${data.requirements.map(item => `<li>${h(item.label)} · ${item.status === 'written' ? '已在方案写出' : item.status === 'missing' ? '正文未见明确答案' : '待核对'}
      ${(item.pages || []).map(page => '第 ' + h(page) + ' 页').join('、')}
      ${item.sourceRefs?.length ? ' · ' + h(item.sourceRefs.join('、')) : item.sourceFound ? ' · 已在资料中找到' : ''}</li>`).join('')}</ul></div>` : '';
  return `<div class="research-next">${h(prompt)}</div>${data.story ? '<strong>' + h(data.story) + '</strong>' : ''}${requirements}${items.join('')}`;
}

function update(panel, root, job, history = false) {
  const { questions, analyses, excerpts, pending, excluded, usedPages } = job.researchProgress;
  const automatic = Number.isInteger(usedPages);
  const done = ['done','failed','cancelled'].includes(job.state);
  const stamp = JSON.stringify([job.researchProgress, job.state]);
  if (panel.dataset.stamp === stamp && panel.dataset.turn === job.id) return;
  if (panel.dataset.turn !== job.id) {
    panel.dataset.turn = job.id;
    panel.innerHTML = '<details class="research-record"><summary></summary><div class="research-body"></div></details>';
  }
  panel.dataset.stamp = stamp;
  const details = panel.firstElementChild;
  const body = details.lastElementChild;
  const counts = automatic ? ['引用资料', excerpts + ' 条原文']
    : ['研究记录', '已分析 ' + analyses + '/' + questions + ' 个问题', excerpts + ' 条原文'];
  if (automatic && usedPages) counts.push('已用于 ' + usedPages + ' 页');
  if (pending && (!automatic || !done)) counts.push(pending + (done ? ' 项待补' : ' 项核对中'));
  if (excluded) counts.push(excluded + ' 项已排除');
  details.firstElementChild.textContent = counts.join(' · ');
  let retried = false;
  async function load() {
    if (!details.open || body.dataset.loading === stamp) return;
    body.dataset.loading = stamp;
    if (!body.childElementCount) body.textContent = '正在读取研究记录…';
    const current = () => details.isConnected && panel.dataset.stamp === stamp;
    try {
      const data = await api('/api/conversations/' + encodeURIComponent(root) + '/research/' + encodeURIComponent(job.id));
      if (!current() || data.jobId !== job.id) return;
      const expanded = new Set([...body.querySelectorAll('details[open]')].map(el => el.dataset.question));
      body.innerHTML = render(data, done, automatic);
      for (const el of body.querySelectorAll('details')) el.open = expanded.has(el.dataset.question);
    } catch {
      if (!current()) return;
      delete body.dataset.loading;
      body.innerHTML = '暂时无法读取研究记录。 <button type="button" class="btn">重新读取</button>';
      body.querySelector('button').onclick = load;
      if (navigator.onLine && !retried) {
        retried = true;
        setTimeout(() => { if (current()) load(); }, 500);
      }
    }
  }
  details.ontoggle = load;
  if (done && pending && !history) details.open = true;
  if (details.open) load();
}

export function updateResearch({ conversationId, job }) {
  const panel = $('#creation-research');
  panel.hidden = !job?.researchProgress;
  if (panel.hidden) {
    panel.replaceChildren();
    delete panel.dataset.turn;
    return;
  }
  update(panel, conversationId || job.conversation, job);
}

export function mountResearch(creation) {
  const nodes = $('#creation-turns').children;
  creation.turns.forEach((turn, i) => {
    if (!turn.researchProgress || !turn.jobId || turn.jobId === creation.job?.id) return;
    const panel = document.createElement('div');
    panel.className = 'research-history';
    nodes[i].append(panel);
    update(panel, creation.conversationId, { ...turn, id:turn.jobId }, true);
  });
  updateResearch(creation);
}

window.addEventListener('online', () => {
  // A terminal SSE snapshot can arrive before the connection is usable for a detail read.
  for (const button of document.querySelectorAll('.research-record[open] .research-body button')) button.click();
});

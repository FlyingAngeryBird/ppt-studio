// Enterprise Admin Console (v1 practical governance: Overview/Drain, Users/Quotas, Global Policy, Templates/Audit).

import { api, getSession, observeAccountReset } from './api.js';
import { refreshHealth } from './create.js';
import { invalidateTemplates } from './templates.js';
import { $, htmlText, timeText, toast } from './utils.js';

let activeTab = 'overview';
let overviewData = null;
let usersData = [];
let settingsData = null;
let templatesData = [];
let auditData = [];
let auditCategory = 'all';
let userRoleFilter = 'all';
let userStatusFilter = 'all';
let showAllTemplates = false;
let editingUser = null;

const ACTION_LABELS = {
  wecom_login: '企微登录',
  mock_login: '测试登录',
  logout: '退出登录',
  admin_drain: '维护排空开关',
  admin_user_status: '员工停用/启用',
  admin_user_role: '管理员权限变更',
  admin_user_override: '调整个人额度',
  admin_settings_update: '修改全局策略',
  template_visibility: '调整模板可见性',
  csrf_failed: 'CSRF 拦截',
  render_denied: '越权访问渲染接口',
  delete_project: '删除作品',
  project_delete: '删除作品',
  remove_job: '删除任务',
  job_delete: '删除任务',
};

function resetAdminState(){
  overviewData = null;
  usersData = [];
  settingsData = null;
  templatesData = [];
  auditData = [];
  editingUser = null;
  const dialog = $('#admin-quota-dialog');
  if (dialog?.open) dialog.close();
}

function syncTabs(){
  document.querySelectorAll('[data-admin-tab]').forEach(btn => {
    const active = btn.dataset.adminTab === activeTab;
    btn.classList.toggle('is-active', active);
    btn.setAttribute('aria-selected', String(active));
  });
  document.querySelectorAll('[data-admin-panel]').forEach(panel => {
    panel.hidden = panel.dataset.adminPanel !== activeTab;
  });
}

function updateHeaderPill(draining){
  const pill = $('#admin-state-pill');
  if (!pill) return;
  pill.classList.toggle('is-draining', Boolean(draining));
  pill.textContent = draining ? '排空维护中' : '运行正常';
}

/* ---------- 1. 概览与排空 ---------- */
async function loadOverview(){
  const box = $('#admin-overview-body');
  if (!box) return;
  if (!overviewData) box.innerHTML = '<p class="admin-note">正在读取运行概览…</p>';
  try {
    overviewData = await api('/api/admin/overview?days=7');
    renderOverview();
  } catch (error) {
    box.innerHTML = `<div class="empty">${htmlText(error.message || '无法加载运营概览。')}</div>`;
  }
}

function renderOverview(){
  const box = $('#admin-overview-body');
  if (!box || !overviewData) return;
  const d = overviewData;
  updateHeaderPill(d.draining);
  const running = d.queue?.running || 0;
  const pending = d.queue?.pending || 0;
  const maxConc = d.queue?.maxConcurrent || 0;

  const modelTotal = (d.byModel || []).reduce((acc, item) => acc + (item.count || 0), 0) || 1;
  const modelRows = (d.byModel || []).length
    ? d.byModel.map(item => {
        const pct = Math.round(((item.count || 0) / modelTotal) * 100);
        return `<div class="admin-bar-row">
          <span class="admin-bar-name" title="${htmlText(item.model)}">${htmlText(item.label || item.model || '未指定')}</span>
          <span class="admin-bar-track"><span class="admin-bar-fill" style="width:${Math.max(pct, item.count ? 4 : 0)}%"></span></span>
          <span class="admin-bar-val">${item.count} 次</span>
        </div>`;
      }).join('')
    : '<p class="admin-note">近 7 天暂无制作记录。</p>';

  const days = d.byDay || [];
  const maxDay = Math.max(1, ...days.map(x => x.count || 0));
  const sparkHtml = days.length
    ? `<div class="admin-spark" aria-label="近 7 天每日制作量">${days.map(item => {
        const h = item.count ? Math.max(8, Math.round((item.count / maxDay) * 52)) : 4;
        const isToday = item.day === d.today;
        return `<div class="admin-spark-col${isToday ? ' is-today' : ''}">
          <span class="admin-spark-num">${item.count}</span>
          <span class="admin-spark-bar" style="height:${h}px"></span>
          <span class="admin-spark-day">${htmlText(item.day.slice(5))}</span>
        </div>`;
      }).join('')}</div>`
    : '';

  box.innerHTML = `
    <div class="admin-kpi-strip">
      <div class="admin-kpi">
        <div class="admin-kpi-label">今日制作量</div>
        <div class="admin-kpi-value">${d.todayCount ?? 0}</div>
        <div class="admin-kpi-meta">北京时间 ${htmlText(d.today || '')}</div>
      </div>
      <div class="admin-kpi">
        <div class="admin-kpi-label">近 ${d.days || 7} 天总制作</div>
        <div class="admin-kpi-value">${d.periodTotal ?? 0}</div>
        <div class="admin-kpi-meta">自 ${htmlText(d.since || '')} 起</div>
      </div>
      <div class="admin-kpi">
        <div class="admin-kpi-label">企业员工数</div>
        <div class="admin-kpi-value">${d.totalUsers ?? 0}</div>
        <div class="admin-kpi-meta">近 ${d.days || 7} 天活跃 ${d.activeUsers ?? 0} · 已停用 ${d.disabledUsers ?? 0}</div>
      </div>
      <div class="admin-kpi">
        <div class="admin-kpi-label">当前任务水位</div>
        <div class="admin-kpi-value">${running} / ${maxConc}</div>
        <div class="admin-kpi-meta">排队等待 ${pending} 个 · 版本 ${htmlText(d.assetVersion || '-')}</div>
      </div>
    </div>

    <div class="admin-split">
      <section class="admin-card">
        <div class="admin-card-head">
          <div>
            <h3>模型使用分布（近 ${d.days || 7} 天）</h3>
            <p class="admin-card-desc">用于评估各模型消耗占比，需要控成本时可在「全局策略」关闭指定模型。</p>
          </div>
        </div>
        <div class="admin-bars">${modelRows}</div>
        ${sparkHtml}
      </section>

      <section class="admin-card admin-drain-card${d.draining ? ' is-draining' : ''}">
        <div class="admin-card-head">
          <div>
            <h3>发版排空控制（Drain Mode）</h3>
            <p class="admin-card-desc">开启后暂停接收新任务，已在制作的 PPT 继续正常完成并推送通知，方便安全发版。</p>
          </div>
          <span class="admin-tag ${d.draining ? 'warn' : 'ok'}">${d.draining ? '排空中' : '接收中'}</span>
        </div>
        <div class="admin-drain-metrics">
          <div><strong>${running}</strong><span>正在制作</span></div>
          <div><strong>${pending}</strong><span>排队中</span></div>
          <div><strong>${running === 0 && pending === 0 ? '可切版' : '等待归零'}</strong><span>发版就绪度</span></div>
        </div>
        <div class="admin-field">
          <label for="admin-drain-reason">维护提示横幅（可选）</label>
          <input id="admin-drain-reason" type="text" maxlength="200"
                 value="${htmlText(d.drainReason || '')}"
                 placeholder="例如：系统即将升级（预计 2 分钟），进行中的任务不受影响">
        </div>
        <button type="button" class="btn ${d.draining ? 'primary' : 'warn'}" id="admin-drain-toggle">
          ${d.draining ? '恢复接收新任务' : '开启排空维护'}
        </button>
      </section>
    </div>`;

  $('#admin-drain-toggle')?.addEventListener('click', async event => {
    const btn = event.currentTarget;
    const nextDraining = !overviewData.draining;
    const reason = ($('#admin-drain-reason')?.value || '').trim();
    if (nextDraining && !confirm('开启排空维护后，全公司员工将暂时无法提交新任务（正在运行的任务会正常跑完）。确定开启？')) {
      return;
    }
    btn.disabled = true;
    try {
      await api('/api/admin/drain', 'POST', { draining: nextDraining, reason });
      toast(nextDraining ? '已开启排空维护模式' : '已恢复正常接收任务');
      await Promise.all([loadOverview(), refreshHealth()]);
    } catch (error) {
      btn.disabled = false;
      toast(error.message || '切换排空状态失败。');
    }
  });
}

/* ---------- 2. 员工与额度 ---------- */
async function loadUsers(){
  const box = $('#admin-users-table');
  if (!box) return;
  if (!usersData.length) box.innerHTML = '<div style="padding:18px" class="admin-note">正在读取员工列表…</div>';
  try {
    const data = await api('/api/admin/users');
    usersData = data.items || [];
    renderUsers();
  } catch (error) {
    box.innerHTML = `<div style="padding:18px" class="admin-note">${htmlText(error.message || '无法读取员工列表。')}</div>`;
  }
}

function quotaSummary(user){
  if (user.role === 'admin') return '<span class="admin-tag violet">管理员不限</span>';
  const limit = user.effectiveDailyLimit;
  const hasOverride = user.override && user.override.dailyLimit !== null && user.override.dailyLimit !== undefined;
  const tag = hasOverride ? ' <span class="admin-tag warn">特批</span>' : '';
  if (!limit || limit <= 0) return `<span class="admin-num">${user.todayUsed || 0} / 不限</span>${tag}`;
  return `<span class="admin-num">${user.todayUsed || 0} / ${limit}</span>${tag}`;
}

function renderUsers(){
  const box = $('#admin-users-table');
  if (!box) return;
  const me = getSession()?.userid || '';
  const query = ($('#admin-user-search')?.value || '').trim().toLowerCase();
  const list = usersData.filter(u => {
    if (userRoleFilter !== 'all' && u.role !== userRoleFilter) return false;
    if (userStatusFilter !== 'all' && u.status !== userStatusFilter) return false;
    if (!query) return true;
    return [u.userid, u.name, u.department, u.override?.note].join(' ').toLowerCase().includes(query);
  });

  const countNote = $('#admin-users-count');
  if (countNote) countNote.textContent = `显示 ${list.length} / ${usersData.length} 名员工`;

  if (!list.length) {
    box.innerHTML = '<div style="padding:20px" class="admin-note">没有匹配的员工记录。</div>';
    return;
  }

  const rows = list.map(u => {
    const isSelf = u.userid === me;
    const locked = isSelf || u.isEnvAdmin;
    const roleTag = u.isEnvAdmin
      ? '<span class="admin-tag violet">保底超管</span>'
      : u.role === 'admin'
        ? '<span class="admin-tag violet">管理员</span>'
        : '<span class="admin-tag neutral">成员</span>';
    const statusTag = u.status === 'active'
      ? '<span class="admin-tag ok">正常</span>'
      : '<span class="admin-tag danger">已停用</span>';
    const lastLogin = u.lastLogin ? timeText(u.lastLogin) : '-';
    const roleBtnText = u.role === 'admin' ? '撤管理员' : '设管理员';
    const statusBtnText = u.status === 'active' ? '停用' : '启用';
    const lockTitle = isSelf ? '不可修改当前登录账号自身权限或状态' : u.isEnvAdmin ? '保底超级管理员受环境变量保护' : '';
    return `<tr>
      <td class="admin-user-cell">
        <strong>${htmlText(u.name || u.userid)}${isSelf ? '（我）' : ''}</strong>
        <span>${htmlText(u.userid)}${u.override?.note ? ' · ' + htmlText(u.override.note) : ''}</span>
      </td>
      <td>${htmlText(u.department || '-')}</td>
      <td>${roleTag}</td>
      <td>${statusTag}</td>
      <td>${quotaSummary(u)}</td>
      <td class="admin-num">${htmlText(lastLogin)}</td>
      <td>
        <div class="admin-row-actions">
          <button type="button" class="btn" data-user-quota="${htmlText(u.userid)}">调额度</button>
          <button type="button" class="btn" data-user-role="${htmlText(u.userid)}"
                  ${locked || (u.status !== 'active' && u.role !== 'admin') ? 'disabled' : ''}
                  ${lockTitle ? `title="${htmlText(lockTitle)}"` : ''}>${roleBtnText}</button>
          <button type="button" class="btn ${u.status === 'active' ? 'danger' : ''}" data-user-status="${htmlText(u.userid)}"
                  ${locked ? 'disabled' : ''}
                  ${lockTitle ? `title="${htmlText(lockTitle)}"` : ''}>${statusBtnText}</button>
        </div>
      </td>
    </tr>`;
  }).join('');

  box.innerHTML = `<table class="admin-table">
    <thead>
      <tr>
        <th>员工</th><th>部门</th><th>角色</th><th>状态</th><th>今日额度</th><th>最近登录</th><th>操作</th>
      </tr>
    </thead>
    <tbody>${rows}</tbody>
  </table>`;
}

function openQuotaDialog(userid){
  const user = usersData.find(u => u.userid === userid);
  if (!user) return;
  editingUser = user;
  const dialog = $('#admin-quota-dialog');
  $('#admin-quota-title').textContent = `调整个人额度 · ${user.name || user.userid}`;
  const ov = user.override || {};
  const mode = (ov.dailyLimit === null || ov.dailyLimit === undefined)
    ? 'inherit'
    : ov.dailyLimit === 0 ? 'unlimited' : 'custom';
  dialog.querySelectorAll('[name="admin-quota-mode"]').forEach(input => {
    input.checked = input.value === mode;
  });
  $('#admin-quota-custom').value = mode === 'custom' ? String(ov.dailyLimit) : String(user.effectiveDailyLimit || 20);
  $('#admin-quota-custom-wrap').hidden = mode !== 'custom';
  $('#admin-quota-conc').value = (ov.maxConcurrentProd === null || ov.maxConcurrentProd === undefined)
    ? '' : String(ov.maxConcurrentProd);
  $('#admin-quota-note').value = ov.note || '';
  if (!dialog.open) dialog.showModal();
}

/* ---------- 3. 全局策略（热生效） ---------- */
async function loadSettings(){
  const box = $('#admin-policy-body');
  if (!box) return;
  if (!settingsData) box.innerHTML = '<p class="admin-note">正在读取全局策略…</p>';
  try {
    settingsData = await api('/api/admin/settings');
    renderSettings();
  } catch (error) {
    box.innerHTML = `<div class="empty">${htmlText(error.message || '无法加载全局策略。')}</div>`;
  }
}

function renderSettings(){
  const box = $('#admin-policy-body');
  if (!box || !settingsData) return;
  const eff = settingsData.effective || {};
  const env = settingsData.envDefaults || {};
  const allowed = new Set(eff.allowedModels || []);
  const modelsHtml = (settingsData.allModels || []).map(m => `
    <label class="admin-check-item">
      <span><strong>${htmlText(m.label)}</strong><small>模型标识：${htmlText(m.id)}</small></span>
      <input type="checkbox" name="admin-allowed-model" value="${htmlText(m.id)}" ${allowed.has(m.id) ? 'checked' : ''}>
    </label>`).join('');

  box.innerHTML = `
    <form id="admin-policy-form">
      <div class="admin-policy-grid">
        <section class="admin-card">
          <div class="admin-card-head">
            <div>
              <h3>默认额度与并发控制</h3>
              <p class="admin-card-desc">生效优先级：个人特批 &gt; 此处全局热配置 &gt; .env 环境变量默认值。</p>
            </div>
          </div>
          <div class="admin-field">
            <label for="pol-daily">普通员工每日 AI 制作额度（份/天）</label>
            <input id="pol-daily" type="number" min="0" max="1000" required value="${Number(eff.dailyLimit ?? 5)}">
            <small>填 0 表示不限制；北京时间每日 00:00 重置（环境变量默认：${Number(env.dailyLimit ?? 5)}）。正式制作和单页 AI 重做计次，普通失败也计次。取消任务、方案讨论和手动精修不计次。</small>
          </div>
          <div class="admin-field">
            <label for="pol-prod-conc">单人同时制作任务上限</label>
            <input id="pol-prod-conc" type="number" min="0" max="20" required value="${Number(eff.maxConcurrentProd ?? 1)}">
            <small>建议设为 1，防止单人占满全公司并发槽位（环境变量默认：${Number(env.maxConcurrentProd ?? 1)}）。</small>
          </div>
          <div class="admin-field">
            <label for="pol-plan-conc">单人同时对话策划上限</label>
            <input id="pol-plan-conc" type="number" min="0" max="20" required value="${Number(eff.maxConcurrentPlan ?? 2)}">
            <small>建议设为 2（环境变量默认：${Number(env.maxConcurrentPlan ?? 2)}）。</small>
          </div>
        </section>

        <section class="admin-card">
          <div class="admin-card-head">
            <div>
              <h3>模型与成本开关</h3>
              <p class="admin-card-desc">控制普通员工可选的模型和 AI 生成配图能力（管理员始终保留全部能力）。</p>
            </div>
          </div>
          <div class="admin-field">
            <label>开放给普通员工的模型（至少保留 1 项）</label>
            <div class="admin-check-list">${modelsHtml}</div>
          </div>
          <div class="admin-field" style="margin-top:16px">
            <label>高成本能力管控</label>
            <label class="admin-check-item">
              <span><strong>允许普通员工使用「AI 生成配图」</strong><small>关闭后普通员工仍可使用网络搜图与上传素材</small></span>
              <input type="checkbox" id="pol-ai-image" ${eff.allowAiImage !== false ? 'checked' : ''}>
            </label>
          </div>
        </section>
      </div>

      <div class="admin-policy-foot">
        <span class="admin-note">保存后立即对全公司生效，无需重启服务，所有变更自动写入审计日志。</span>
        <div class="admin-policy-btns">
          <button type="button" class="btn" id="admin-policy-reset">恢复环境变量默认</button>
          <button type="submit" class="btn primary" id="admin-policy-save">保存并立即生效</button>
        </div>
      </div>
    </form>`;

  $('#admin-policy-form')?.addEventListener('submit', async event => {
    event.preventDefault();
    const checkedModels = [...document.querySelectorAll('[name="admin-allowed-model"]:checked')].map(el => el.value);
    if (!checkedModels.length) {
      toast('至少需要为普通员工保留 1 个可用模型。');
      return;
    }
    const payload = {
      dailyLimit: Number($('#pol-daily').value),
      maxConcurrentProd: Number($('#pol-prod-conc').value),
      maxConcurrentPlan: Number($('#pol-plan-conc').value),
      allowedModels: checkedModels,
      allowAiImage: Boolean($('#pol-ai-image').checked),
    };
    const btn = $('#admin-policy-save');
    btn.disabled = true;
    try {
      settingsData = await api('/api/admin/settings', 'POST', payload);
      renderSettings();
      await refreshHealth();
      toast('已保存全局策略并立即生效');
    } catch (error) {
      btn.disabled = false;
      toast(error.message || '保存全局策略失败。');
    }
  });

  $('#admin-policy-reset')?.addEventListener('click', async event => {
    if (!confirm('确定清除后台自定义配置，恢复为服务器 .env 默认策略？')) return;
    const btn = event.currentTarget;
    btn.disabled = true;
    try {
      settingsData = await api('/api/admin/settings', 'POST', { reset: true });
      renderSettings();
      await refreshHealth();
      toast('已恢复环境变量默认策略');
    } catch (error) {
      btn.disabled = false;
      toast(error.message || '恢复默认策略失败。');
    }
  });
}

/* ---------- 4. 模板治理与审计日志 ---------- */
async function loadGovernance(){
  const tplBox = $('#admin-templates-list');
  const auditBox = $('#admin-audit-table');
  if (tplBox && !templatesData.length) tplBox.innerHTML = '<div style="padding:16px" class="admin-note">正在加载模板列表…</div>';
  if (auditBox && !auditData.length) auditBox.innerHTML = '<div style="padding:16px" class="admin-note">正在加载审计日志…</div>';
  try {
    const [tplRes, auditRes] = await Promise.all([
      api('/api/templates'),
      api(`/api/admin/audit?limit=100&category=${encodeURIComponent(auditCategory)}`),
    ]);
    templatesData = tplRes.items || [];
    auditData = auditRes.items || [];
    renderTemplatesAdmin();
    renderAudit();
  } catch (error) {
    toast(error.message || '加载模板与审计数据失败。');
  }
}

function renderTemplatesAdmin(){
  const box = $('#admin-templates-list');
  if (!box) return;
  const list = showAllTemplates ? templatesData : templatesData.filter(t => t.source === 'local');
  if (!list.length) {
    box.innerHTML = '<div style="padding:18px" class="admin-note">暂无员工提取的本地模板。勾选右上角「包含内建模板」可管理全部模板可见性。</div>';
    return;
  }
  const rows = list.map(t => {
    const isPrivate = t.visibility === 'private';
    const nextVis = isPrivate ? 'public' : 'private';
    return `<tr>
      <td class="admin-user-cell">
        <strong>${htmlText(t.nameZh || t.id)}</strong>
        <span>${htmlText(t.id)} · ${htmlText(t.kindLabel || t.kind)}</span>
      </td>
      <td>${t.source === 'local' ? '<span class="admin-tag violet">本地提取</span>' : '<span class="admin-tag neutral">系统内建</span>'}</td>
      <td>${htmlText(t.ownerId || '系统')}</td>
      <td>${isPrivate ? '<span class="admin-tag warn">仅私有</span>' : '<span class="admin-tag ok">全公司共享</span>'}</td>
      <td>
        <div class="admin-row-actions">
          <button type="button" class="btn" data-tpl-vis="${htmlText(t.id)}" data-next-vis="${nextVis}">
            ${isPrivate ? '设为全公司共享' : '转为私有'}
          </button>
        </div>
      </td>
    </tr>`;
  }).join('');
  box.innerHTML = `<table class="admin-table">
    <thead><tr><th>模板名称</th><th>来源</th><th>归属</th><th>可见范围</th><th>操作</th></tr></thead>
    <tbody>${rows}</tbody>
  </table>`;
}

function renderAudit(){
  const box = $('#admin-audit-table');
  if (!box) return;
  if (!auditData.length) {
    box.innerHTML = '<div style="padding:18px" class="admin-note">该分类下暂无审计记录。</div>';
    return;
  }
  const rows = auditData.map(item => {
    const statusCls = item.status === 'ok' ? 'ok' : (item.status === 'forbidden' || item.status === 'denied') ? 'danger' : 'neutral';
    const label = ACTION_LABELS[item.action] || item.action;
    return `<tr>
      <td class="admin-num">${htmlText(item.ts ? timeText(item.ts) : '-')}</td>
      <td>${htmlText(item.userid || '匿名')}</td>
      <td><strong>${htmlText(label)}</strong></td>
      <td>${htmlText(item.target || '-')}</td>
      <td><span class="admin-tag ${statusCls}">${htmlText(item.status || 'ok')}</span></td>
      <td class="admin-num">${htmlText(item.ip || '-')}</td>
      <td>${htmlText(item.detail || '')}</td>
    </tr>`;
  }).join('');
  box.innerHTML = `<table class="admin-table">
    <thead><tr><th>时间</th><th>员工</th><th>操作</th><th>对象</th><th>结果</th><th>来源 IP</th><th>详情</th></tr></thead>
    <tbody>${rows}</tbody>
  </table>`;
}

async function loadActiveTab(){
  syncTabs();
  if (activeTab === 'overview') return loadOverview();
  if (activeTab === 'users') return loadUsers();
  if (activeTab === 'policy') return loadSettings();
  if (activeTab === 'governance') return loadGovernance();
}

function loadAdmin(){
  return loadActiveTab();
}

function mountAdmin(){
  observeAccountReset(resetAdminState);

  document.querySelectorAll('[data-admin-tab]').forEach(btn => {
    btn.addEventListener('click', () => {
      activeTab = btn.dataset.adminTab;
      loadActiveTab();
    });
  });

  $('#admin-refresh')?.addEventListener('click', () => loadActiveTab());

  $('#admin-user-search')?.addEventListener('input', () => renderUsers());
  $('#admin-user-role-filter')?.addEventListener('change', event => {
    userRoleFilter = event.target.value;
    renderUsers();
  });
  $('#admin-user-status-filter')?.addEventListener('change', event => {
    userStatusFilter = event.target.value;
    renderUsers();
  });

  $('#admin-users-table')?.addEventListener('click', async event => {
    const quotaBtn = event.target.closest('[data-user-quota]');
    if (quotaBtn) { openQuotaDialog(quotaBtn.dataset.userQuota); return; }

    const roleBtn = event.target.closest('[data-user-role]');
    if (roleBtn) {
      const userid = roleBtn.dataset.userRole;
      const user = usersData.find(u => u.userid === userid);
      if (!user) return;
      const nextRole = user.role === 'admin' ? 'member' : 'admin';
      const label = nextRole === 'admin' ? '设为管理员' : '撤销管理员权限';
      if (!confirm(`确定将「${user.name || userid}」${label}？`)) return;
      roleBtn.disabled = true;
      try {
        await api(`/api/admin/users/${encodeURIComponent(userid)}/role`, 'POST', { role: nextRole });
        toast(`已将 ${user.name || userid} ${label}`);
        await loadUsers();
      } catch (error) {
        roleBtn.disabled = false;
        toast(error.message || '修改角色失败。');
      }
      return;
    }

    const statusBtn = event.target.closest('[data-user-status]');
    if (statusBtn) {
      const userid = statusBtn.dataset.userStatus;
      const user = usersData.find(u => u.userid === userid);
      if (!user) return;
      const nextStatus = user.status === 'active' ? 'disabled' : 'active';
      const msg = nextStatus === 'disabled'
        ? `停用「${user.name || userid}」后将立即退出其所有在线会话并禁止登录。确定停用？`
        : `确定重新启用「${user.name || userid}」？`;
      if (!confirm(msg)) return;
      statusBtn.disabled = true;
      try {
        await api(`/api/admin/users/${encodeURIComponent(userid)}/status`, 'POST', { status: nextStatus });
        toast(nextStatus === 'disabled' ? '已停用账号并退出其在线会话' : '已重新启用该员工账号');
        await loadUsers();
      } catch (error) {
        statusBtn.disabled = false;
        toast(error.message || '修改员工状态失败。');
      }
    }
  });

  const dialog = $('#admin-quota-dialog');
  dialog?.querySelectorAll('[name="admin-quota-mode"]').forEach(input => {
    input.addEventListener('change', () => {
      $('#admin-quota-custom-wrap').hidden = input.value !== 'custom';
    });
  });
  $('#admin-quota-cancel')?.addEventListener('click', () => dialog.close());
  $('#admin-quota-close')?.addEventListener('click', () => dialog.close());
  dialog?.addEventListener('click', event => {
    if (event.target === dialog) dialog.close();
  });
  $('#admin-quota-form')?.addEventListener('submit', async event => {
    event.preventDefault();
    if (!editingUser) return;
    const mode = dialog.querySelector('[name="admin-quota-mode"]:checked')?.value || 'inherit';
    const dailyLimit = mode === 'inherit' ? null : mode === 'unlimited' ? 0 : Number($('#admin-quota-custom').value);
    const rawConc = $('#admin-quota-conc').value.trim();
    const maxConcurrentProd = rawConc === '' ? null : Number(rawConc);
    const note = $('#admin-quota-note').value.trim();
    const saveBtn = $('#admin-quota-save');
    saveBtn.disabled = true;
    try {
      await api(`/api/admin/users/${encodeURIComponent(editingUser.userid)}/override`, 'POST', {
        dailyLimit, maxConcurrentProd, note,
      });
      dialog.close();
      toast('已保存个人额度配置');
      await Promise.all([loadUsers(), refreshHealth()]);
    } catch (error) {
      toast(error.message || '保存个人额度失败。');
    } finally {
      saveBtn.disabled = false;
    }
  });

  $('#admin-show-all-templates')?.addEventListener('change', event => {
    showAllTemplates = Boolean(event.target.checked);
    renderTemplatesAdmin();
  });

  $('#admin-templates-list')?.addEventListener('click', async event => {
    const btn = event.target.closest('[data-tpl-vis]');
    if (!btn) return;
    const tid = btn.dataset.tplVis;
    const nextVis = btn.dataset.nextVis;
    btn.disabled = true;
    try {
      await api(`/api/admin/templates/${encodeURIComponent(tid)}/visibility`, 'POST', { visibility: nextVis });
      invalidateTemplates();
      toast(nextVis === 'public' ? '已设为全公司共享模板' : '已转为私有模板');
      await loadGovernance();
    } catch (error) {
      btn.disabled = false;
      toast(error.message || '修改模板可见性失败。');
    }
  });

  document.querySelectorAll('[data-audit-cat]').forEach(chip => {
    chip.addEventListener('click', () => {
      auditCategory = chip.dataset.auditCat;
      document.querySelectorAll('[data-audit-cat]').forEach(c => c.classList.toggle('is-active', c === chip));
      loadGovernance();
    });
  });

  $('#admin-audit-export')?.addEventListener('click', () => {
    window.location.assign(`/api/admin/audit?limit=1000&category=${encodeURIComponent(auditCategory)}&format=csv`);
  });
}

export {
  loadAdmin,
  mountAdmin,
  resetAdminState,
};

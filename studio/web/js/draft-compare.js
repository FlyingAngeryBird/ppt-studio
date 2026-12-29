// Draw only server-generated data in a non-interactive image context.
export function mountComparison(host, report) {
  let pair = report?.layoutPreview;
  if (!host || !pair) return;
  if (!pair.pages.length) {
    host.textContent = '本次修改不影响页面排版。';
    return;
  }
  host.innerHTML = `<div class="draft-frame">
    <div class="draft-bar">
      <select aria-label="切换对照页">${pair.pages.map(n => `<option value="${Number(n)}">第 ${Number(n)} 页</option>`).join('')}</select>
      <div role="group" aria-label="对照版本">
        <button type="button" data-side="before">修改前</button>
        <button type="button" data-side="after">修改后</button>
      </div>
      <button type="button" data-enlarge>放大查看</button>
    </div>
    <img alt="" width="1280" height="720" decoding="async">
    <small role="status"></small>
  </div><dialog class="draft-zoom" aria-label="放大页面对照"></dialog>`;
  const panel = host.querySelector('.draft-frame');
  const dialog = host.querySelector('dialog');
  const enlarge = panel.querySelector('[data-enlarge]');
  const image = panel.querySelector('img');
  const select = panel.querySelector('select');
  const status = panel.querySelector('[role="status"]');
  const switches = panel.querySelectorAll('[data-side]');
  let side = 'after';
  let generation = 0;
  select.value = String(pair.page);
  select.disabled = pair.pages.length < 2;

  function unavailable(message) {
    image.hidden = true;
    status.textContent = message;
    switches.forEach(el => { el.disabled = true; });
  }
  function show() {
    if (pair.unavailable || !/^[A-Za-z0-9+/]+={0,2}$/.test(pair[side] || '')) {
      unavailable('本页暂时无法绘制，请核对下方文字和数据。');
      return;
    }
    switches.forEach(el => {
      el.disabled = false;
      el.setAttribute('aria-pressed', String(el.dataset.side === side));
    });
    image.alt = `第 ${Number(pair.page)} 页${side === 'before' ? '修改前' : '修改后'}版面`;
    image.src = 'data:image/svg+xml;base64,' + pair[side];
    image.hidden = false;
    status.textContent = pair.reserved ? '配图只显示预留区域。' : '';
  }
  image.onerror = () => unavailable('本页暂时无法显示，请核对下方文字和数据。');
  switches.forEach(btn => {
    btn.onclick = () => { side = btn.dataset.side; show(); };
  });
  select.onchange = async () => {
    const n = Number(select.value);
    const seq = ++generation;
    if (n === pair.page) return show();
    unavailable('正在绘制第 ' + n + ' 页…');
    try {
      const next = await report.loadDrawing(n);
      if (!host.isConnected || generation !== seq) return;
      if (next?.page !== n) throw new Error('stale');
      pair = report.layoutPreview = next;
      show();
    } catch {
      if (!host.isConnected || generation !== seq) return;
      select.value = String(pair.page);
      show();
      status.textContent = '无法切换页面，已返回上一页。请重新预览。';
    }
  };
  enlarge.onclick = () => {
    if (dialog.open) return dialog.close();
    dialog.append(panel);
    enlarge.textContent = '收起对照';
    dialog.showModal();
    enlarge.focus();
  };
  dialog.onclose = () => {
    host.prepend(panel);
    enlarge.textContent = '放大查看';
    enlarge.focus({preventScroll:true});
  };
  show();
}

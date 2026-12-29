// Left slide rail (drag-reorder, duplicate, delete), top toolbar state and right property inspector.

import {
  elementTypeLabel,
  findImageInside,
  getElementTextValue,
  localTag,
  normalizeColorHex,
  parentGroupOf,
  parseNum,
} from './editor-canvas.js';
import {
  EditorColorPicker,
  buildColorFieldHtml,
  wireColorField,
} from './editor-color-picker.js';
import { htmlText } from './utils.js';

const FONT_GROUPS = [
  {
    label: '常用办公中文字体',
    items: [
      { value: 'Microsoft YaHei', name: '微软雅黑', sub: 'Microsoft YaHei', keywords: 'weiruanyahei wryh yahei yh msyh 无衬线' },
      { value: 'PingFang SC', name: '苹方', sub: 'PingFang SC', keywords: 'pingfang pf pfsc mac 苹果 无衬线' },
      { value: 'DengXian', name: '等线', sub: 'DengXian', keywords: 'dengxian dx office 无衬线' },
      { value: 'SimHei', name: '黑体', sub: 'SimHei', keywords: 'heiti ht zhonghei 无衬线 粗体' },
      { value: 'SimSun', name: '宋体', sub: 'SimSun', keywords: 'songti st zhongsong 衬线 公文' },
      { value: 'FangSong', name: '仿宋', sub: 'FangSong', keywords: 'fangsong fs gb2312 公文 衬线' },
      { value: 'KaiTi', name: '楷体', sub: 'KaiTi', keywords: 'kaiti kt kaishu gb2312 书法 手写' },
      { value: 'STZhongsong', name: '华文中宋', sub: 'STZhongsong', keywords: 'huawenzhongsong hwzs zhongsong zs 衬线 标题 公文' },
      { value: 'Source Han Sans SC', name: '思源黑体', sub: 'Source Han Sans', keywords: 'siyuanheiti syht siyuan sy shs 无衬线' },
      { value: 'Source Han Serif SC', name: '思源宋体', sub: 'Source Han Serif', keywords: 'siyuansongti syst siyuan sy 衬线' },
      { value: 'Noto Sans SC', name: 'Noto 黑体', sub: 'Noto Sans SC', keywords: 'noto heiti sans sc 谷歌 无衬线' },
      { value: 'Microsoft YaHei Light', name: '微软雅黑 Light', sub: '细体', keywords: 'weiruanyahei wryh yahei yh light xiti 细体' },
      { value: 'STHeiti', name: '华文黑体', sub: 'STHeiti', keywords: 'huawenheiti hwht stheiti 无衬线' },
      { value: 'STSong', name: '华文宋体', sub: 'STSong', keywords: 'huawensongti hwst stsong 衬线' },
      { value: 'STKaiti', name: '华文楷体', sub: 'STKaiti', keywords: 'huawenkaiti hwkt stkaiti 楷书' },
      { value: 'Microsoft JhengHei', name: '微软正黑体', sub: '繁体中文', keywords: 'weiruanzhengheiti wrzh zhenghei zh fanti 繁体' },
    ],
  },
  {
    label: '常用办公英文字体',
    items: [
      { value: 'Calibri', name: 'Calibri', sub: 'Office 经典', keywords: 'calibri office sans 无衬线' },
      { value: 'Aptos', name: 'Aptos', sub: 'Office 新默认', keywords: 'aptos office sans 无衬线' },
      { value: 'Arial', name: 'Arial', sub: '经典无衬线', keywords: 'arial sans 无衬线' },
      { value: 'Helvetica Neue', name: 'Helvetica Neue', sub: '现代无衬线', keywords: 'helvetica neue mac sans 无衬线' },
      { value: 'Segoe UI', name: 'Segoe UI', sub: 'Windows 界面', keywords: 'segoe ui windows sans 无衬线' },
      { value: 'Times New Roman', name: 'Times New Roman', sub: '经典衬线', keywords: 'times new roman tnr serif 衬线 论文' },
      { value: 'Georgia', name: 'Georgia', sub: '优雅衬线', keywords: 'georgia serif 衬线' },
      { value: 'Cambria', name: 'Cambria', sub: 'Office 衬线', keywords: 'cambria office serif 衬线' },
      { value: 'Garamond', name: 'Garamond', sub: '古典衬线', keywords: 'garamond serif 衬线' },
      { value: 'Verdana', name: 'Verdana', sub: '高可读无衬线', keywords: 'verdana sans 无衬线' },
      { value: 'Tahoma', name: 'Tahoma', sub: '紧凑无衬线', keywords: 'tahoma sans 无衬线' },
      { value: 'Trebuchet MS', name: 'Trebuchet MS', sub: '展示无衬线', keywords: 'trebuchet ms sans 无衬线' },
    ],
  },
  {
    label: '等宽 / 代码字体',
    items: [
      { value: 'Consolas', name: 'Consolas', sub: '等宽代码', keywords: 'consolas mono code 等宽 代码' },
      { value: 'Courier New', name: 'Courier New', sub: '打字机等宽', keywords: 'courier new mono code 等宽 代码' },
      { value: 'SF Mono', name: 'SF Mono', sub: 'macOS 等宽', keywords: 'sf mono mac code 等宽 代码' },
    ],
  },
];

const ALL_FONT_ITEMS = FONT_GROUPS.flatMap(g => g.items);
const FONT_BY_VALUE = new Map(ALL_FONT_ITEMS.map(item => [item.value, item]));
const RECENT_FONTS_KEY = 'ppt-studio-editor-recent-fonts';
const FONT_VALUE_RE = /^[^<>"';{}\\\r\n\x00]{1,160}$/;

const FONT_ALIASES = {
  微软雅黑: 'Microsoft YaHei',
  '微软雅黑 light': 'Microsoft YaHei Light',
  苹方: 'PingFang SC',
  '苹方-简': 'PingFang SC',
  等线: 'DengXian',
  黑体: 'SimHei',
  宋体: 'SimSun',
  仿宋: 'FangSong',
  仿宋_gb2312: 'FangSong',
  楷体: 'KaiTi',
  楷体_gb2312: 'KaiTi',
  华文中宋: 'STZhongsong',
  思源黑体: 'Source Han Sans SC',
  思源宋体: 'Source Han Serif SC',
  华文黑体: 'STHeiti',
  华文宋体: 'STSong',
  华文楷体: 'STKaiti',
  微软正黑体: 'Microsoft JhengHei',
};

const FONT_SIZE_PRESETS = [12, 14, 16, 18, 20, 24, 28, 32, 36, 40, 44, 48, 56, 64, 72, 96];

function normalizeFontChoice(raw) {
  const cleaned = String(raw || 'PingFang SC').replace(/['"]/g, '').split(',')[0].trim();
  const alias = FONT_ALIASES[cleaned.toLowerCase()];
  if (alias) return alias;
  for (const item of ALL_FONT_ITEMS) {
    if (item.value.toLowerCase() === cleaned.toLowerCase()) return item.value;
  }
  return cleaned || 'PingFang SC';
}

function getFontMeta(value) {
  const hit = FONT_BY_VALUE.get(value);
  if (hit) return hit;
  return { value, name: value, sub: '当前 / 自定义', keywords: value.toLowerCase() };
}

function fontPreviewCss(value) {
  const safe = String(value || '').replace(/['"\\;\r\n<>]/g, '').trim();
  if (!safe) return 'inherit';
  return `'${safe}', 'PingFang SC', 'Microsoft YaHei', sans-serif`;
}

function loadRecentFonts() {
  try {
    const raw = JSON.parse(localStorage.getItem(RECENT_FONTS_KEY) || '[]');
    if (!Array.isArray(raw)) return [];
    return raw.filter(v => typeof v === 'string' && FONT_VALUE_RE.test(v)).slice(0, 4);
  } catch {
    return [];
  }
}

function recordRecentFont(value) {
  if (!value || !FONT_VALUE_RE.test(value)) return;
  try {
    const next = [value, ...loadRecentFonts().filter(v => v !== value)].slice(0, 4);
    localStorage.setItem(RECENT_FONTS_KEY, JSON.stringify(next));
  } catch {}
}

function matchFontQuery(item, tokens) {
  if (!tokens.length) return true;
  const hay = `${item.name} ${item.value} ${item.sub || ''} ${item.keywords || ''}`.toLowerCase();
  return tokens.every(tok => hay.includes(tok));
}

function svgToDataUrl(svgString) {
  return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svgString);
}

class EditorPanel {
  constructor({ root, store, canvas, onReplaceImage, onSave, onClose, onStatus }) {
    this.root = root;
    this.store = store;
    this.canvas = canvas;
    this.onReplaceImage = onReplaceImage;
    this.onSave = onSave;
    this.onClose = onClose;
    this.onStatus = onStatus || (() => {});

    this.railWrapEl = root.querySelector('#sse-rail-wrap');
    this.railEl = root.querySelector('#sse-rail');
    this.railToggleBtn = root.querySelector('#sse-rail-toggle');
    this.slidesEl = root.querySelector('#sse-slide-list');
    this.slideCountEl = root.querySelector('#sse-slide-count');
    this.inspectorEl = root.querySelector('#sse-inspector-body');
    this.titleEl = root.querySelector('#sse-title');
    this.badgeEl = root.querySelector('#sse-change-badge');
    this.nativeBadgeEl = root.querySelector('#sse-native-badge');
    this.btnUndo = root.querySelector('#sse-undo');
    this.btnRedo = root.querySelector('#sse-redo');
    this.btnLayerFront = root.querySelector('#sse-layer-front');
    this.btnLayerBack = root.querySelector('#sse-layer-back');
    this.btnDup = root.querySelector('#sse-duplicate');
    this.btnDel = root.querySelector('#sse-delete');
    this.btnSnap = root.querySelector('#sse-snap');
    this.zoomOutBtn = root.querySelector('#sse-zoom-out');
    this.zoomInBtn = root.querySelector('#sse-zoom-in');
    this.zoomPctBtn = root.querySelector('#sse-zoom-pct');
    this.zoomValueEl = root.querySelector('#sse-zoom-value');
    this.zoomMenu = root.querySelector('#sse-zoom-menu');
    this.zoomFitBtn = root.querySelector('#sse-zoom-fit');
    this.btnSave = root.querySelector('#sse-save');
    this.btnSaveLabel = this.btnSave?.querySelector('.sse-save-label') || this.btnSave;
    this.btnClose = root.querySelector('#sse-close');

    this.dragSourceIndex = -1;
    this.railCollapsed = false;
    this.fontPopover = null;
    this.fontSearchInput = null;
    this.fontSearchClear = null;
    this.fontListEl = null;
    this.fontPickerState = null;
    this.colorPicker = new EditorColorPicker({ root: this.root, inspectorEl: this.inspectorEl, canvas: this.canvas });
    this._bindToolbar();
    this._initFontPopover();
    try {
      if (localStorage.getItem('ppt-studio-editor-rail-collapsed') === '1') {
        this.setRailCollapsed(true, { persist: false });
      }
    } catch {}
  }

  setRailCollapsed(collapsed, { persist = true } = {}) {
    this.railCollapsed = Boolean(collapsed);
    this.railWrapEl?.classList.toggle('is-collapsed', this.railCollapsed);
    this.railEl?.classList.toggle('is-collapsed', this.railCollapsed);
    if (this.railToggleBtn) {
      const label = this.railCollapsed ? '展开页面栏' : '收起页面栏';
      this.railToggleBtn.setAttribute('aria-expanded', String(!this.railCollapsed));
      this.railToggleBtn.setAttribute('aria-label', label);
      this.railToggleBtn.setAttribute('data-tip', `${label} (⌘/Ctrl + \\)`);
    }
    if (persist) {
      try { localStorage.setItem('ppt-studio-editor-rail-collapsed', this.railCollapsed ? '1' : '0'); } catch {}
    }
    requestAnimationFrame(() => this.canvas?.updateScale());
  }

  toggleRail() {
    this.setRailCollapsed(!this.railCollapsed);
  }

  _closeZoomMenu() {
    if (!this.zoomMenu || this.zoomMenu.hidden) return;
    this.zoomMenu.hidden = true;
    this.zoomPctBtn?.setAttribute('aria-expanded', 'false');
  }

  _bindToolbar() {
    this.btnClose.onclick = () => this.onClose?.();
    this.btnSave.onclick = () => this.onSave?.();
    this.btnUndo.onclick = () => {
      if (this.store.undo()) this.onStatus('已撤销上一步操作。');
    };
    this.btnRedo.onclick = () => {
      if (this.store.redo()) this.onStatus('已重做上一步操作。');
    };
    this.btnLayerFront.onclick = () => this.canvas.reorderLayer('front');
    this.btnLayerBack.onclick = () => this.canvas.reorderLayer('back');
    this.btnDup.onclick = () => this.canvas.duplicateSelection();
    this.btnDel.onclick = () => this.canvas.deleteSelection();
    this.btnSnap.onclick = () => this.store.setSnap(!this.store.snapEnabled);
    if (this.railToggleBtn) this.railToggleBtn.onclick = () => this.toggleRail();

    this.zoomOutBtn.onclick = () => this.canvas.stepZoom(-1);
    this.zoomInBtn.onclick = () => this.canvas.stepZoom(1);
    this.zoomFitBtn.onclick = () => {
      this._closeZoomMenu();
      this.canvas.setZoomAnchored('fit');
    };
    this.zoomPctBtn.onclick = ev => {
      ev.stopPropagation();
      const willOpen = this.zoomMenu.hidden;
      this.zoomMenu.hidden = !willOpen;
      this.zoomPctBtn.setAttribute('aria-expanded', String(willOpen));
    };
    this.zoomMenu.onclick = ev => {
      const btn = ev.target.closest('[data-zoom-preset]');
      if (!btn) return;
      const preset = btn.dataset.zoomPreset;
      this._closeZoomMenu();
      this.canvas.setZoomAnchored(preset === 'fit' ? 'fit' : Number(preset));
    };
    document.addEventListener('pointerdown', ev => {
      if (!this.zoomMenu.hidden && !this.zoomMenu.contains(ev.target) && !this.zoomPctBtn.contains(ev.target)) {
        this._closeZoomMenu();
      }
      if (this.isFontPopoverOpen()) {
        const trigger = this.fontPickerState?.triggerEl;
        if (!this.fontPopover.contains(ev.target) && !trigger?.contains(ev.target)) {
          this.closeFontPopover({ restore: true });
        }
      }
    });
    window.addEventListener('resize', () => {
      if (this.isFontPopoverOpen()) this._positionFontPopover();
    });
    this.inspectorEl?.addEventListener('scroll', () => {
      if (this.isFontPopoverOpen()) this._positionFontPopover();
    });
  }

  _initFontPopover() {
    if (this.fontPopover) return;
    const pop = document.createElement('div');
    pop.id = 'sse-font-popover';
    pop.className = 'sse-font-popover';
    pop.hidden = true;
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', '选择字体');
    pop.innerHTML = `
      <div class="sse-font-search-wrap">
        <div class="sse-font-search-box">
          <svg class="sse-font-search-ic" width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <circle cx="7.2" cy="7.2" r="4.8" stroke="currentColor" stroke-width="1.5"/>
            <path d="M10.9 10.9L14 14" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
          </svg>
          <input type="text" id="sse-font-search" class="sse-font-search" placeholder="搜索字体、英文或拼音，如 宋体 / yh" autocomplete="off" spellcheck="false">
          <button type="button" id="sse-font-search-clear" class="sse-font-search-clear" hidden aria-label="清空搜索">×</button>
        </div>
      </div>
      <div class="sse-font-list" id="sse-font-list" role="listbox" aria-label="字体列表"></div>
      <div class="sse-font-foot">
        <span>悬停或 <kbd>↑</kbd><kbd>↓</kbd> 实时预览</span>
        <span><kbd>↵</kbd> 确认 · <kbd>Esc</kbd> 取消</span>
      </div>
    `;
    this.root.append(pop);
    this.fontPopover = pop;
    this.fontSearchInput = pop.querySelector('#sse-font-search');
    this.fontSearchClear = pop.querySelector('#sse-font-search-clear');
    this.fontListEl = pop.querySelector('#sse-font-list');

    this.fontSearchInput.addEventListener('input', () => {
      this._renderFontOptions(this.fontSearchInput.value);
    });
    this.fontSearchClear.addEventListener('click', () => {
      this.fontSearchInput.value = '';
      this._renderFontOptions('');
      this.fontSearchInput.focus();
    });
    this.fontSearchInput.addEventListener('keydown', ev => {
      if (!this.isFontPopoverOpen()) return;
      const st = this.fontPickerState;
      const count = st?.flatValues?.length || 0;
      if (ev.key === 'Escape') {
        ev.preventDefault();
        ev.stopPropagation();
        this.closeFontPopover({ restore: true, refocus: true });
        return;
      }
      if (ev.key === 'ArrowDown' && count) {
        ev.preventDefault();
        const next = st.focusedIndex < 0 ? 0 : (st.focusedIndex + 1) % count;
        this._setFontFocusedIndex(next, { preview: true, scroll: true });
        return;
      }
      if (ev.key === 'ArrowUp' && count) {
        ev.preventDefault();
        const next = st.focusedIndex <= 0 ? count - 1 : st.focusedIndex - 1;
        this._setFontFocusedIndex(next, { preview: true, scroll: true });
        return;
      }
      if (ev.key === 'Enter') {
        ev.preventDefault();
        if (!count) return;
        const pickIdx = st.focusedIndex >= 0 ? st.focusedIndex : 0;
        const picked = st.flatValues[pickIdx];
        if (picked) this._commitFontChoice(picked);
      }
    });

    this.fontListEl.addEventListener('pointermove', ev => {
      const opt = ev.target.closest('.sse-font-option');
      if (!opt || !this.fontPickerState) return;
      const idx = Number(opt.dataset.optIndex);
      const val = opt.dataset.fontValue || '';
      if (Number.isInteger(idx) && (idx !== this.fontPickerState.focusedIndex || val !== this.fontPickerState.previewedValue)) {
        this._setFontFocusedIndex(idx, { preview: true, scroll: false });
      }
    });
    this.fontListEl.addEventListener('mouseleave', () => {
      if (!this.fontPickerState) return;
      this.fontPickerState.previewedValue = null;
      this.canvas.clearStylePreview();
    });
    this.fontListEl.addEventListener('mousedown', ev => {
      if (ev.target.closest('.sse-font-option')) ev.preventDefault();
    });
    this.fontListEl.addEventListener('click', ev => {
      const opt = ev.target.closest('.sse-font-option');
      if (!opt) return;
      const value = opt.dataset.fontValue;
      if (value) this._commitFontChoice(value);
    });
  }

  isFontPopoverOpen() {
    return Boolean(this.fontPopover && !this.fontPopover.hidden && this.fontPickerState);
  }

  hasOpenPopover() {
    return this.isFontPopoverOpen() || Boolean(this.colorPicker?.isOpen());
  }

  closeActivePopovers({ restore = true, refocus = false } = {}) {
    if (this.isFontPopoverOpen()) this.closeFontPopover({ restore, refocus });
    if (this.colorPicker?.isOpen()) this.colorPicker.close({ restore, refocus });
  }

  openFontPopover({ ids, currentFont, triggerEl }) {
    this._initFontPopover();
    this.colorPicker?.close({ restore: true });
    if (this.isFontPopoverOpen() && this.fontPickerState.triggerEl === triggerEl) {
      this.closeFontPopover({ restore: true, refocus: true });
      return;
    }
    this.closeFontPopover({ restore: true });
    this.fontPickerState = { ids, currentFont, triggerEl, focusedIndex: -1, flatValues: [], previewedValue: null };
    triggerEl.setAttribute('aria-expanded', 'true');
    triggerEl.classList.add('is-open');
    this.fontSearchInput.value = '';
    this._renderFontOptions('');
    this.fontPopover.hidden = false;
    this._positionFontPopover();
    const activeOpt = this.fontListEl.querySelector('.sse-font-option.is-active');
    if (activeOpt) activeOpt.scrollIntoView({ block: 'center' });
    this.fontSearchInput.focus();
  }

  closeFontPopover({ restore = true, refocus = false } = {}) {
    if (restore) this.canvas?.clearStylePreview();
    const triggerEl = this.fontPickerState?.triggerEl;
    if (triggerEl?.isConnected) {
      triggerEl.setAttribute('aria-expanded', 'false');
      triggerEl.classList.remove('is-open');
    }
    this.fontPickerState = null;
    if (this.fontPopover) this.fontPopover.hidden = true;
    if (refocus && triggerEl?.isConnected) triggerEl.focus();
  }

  _positionFontPopover() {
    if (!this.isFontPopoverOpen()) return;
    const trigger = this.fontPickerState.triggerEl;
    if (!trigger?.isConnected) {
      this.closeFontPopover({ restore: true });
      return;
    }
    const rect = trigger.getBoundingClientRect();
    const inspRect = this.inspectorEl?.getBoundingClientRect();
    if (inspRect && (rect.bottom < inspRect.top || rect.top > inspRect.bottom)) {
      this.closeFontPopover({ restore: true });
      return;
    }
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const popW = Math.min(272, vw - 24);
    const canDockLeft = inspRect && inspRect.left - popW - 14 >= 12;
    if (canDockLeft) {
      const desiredH = 420;
      const top = Math.max(12, Math.min(rect.top - 48, vh - desiredH - 12));
      const maxH = Math.max(220, Math.min(desiredH, vh - top - 12));
      this.fontPopover.style.width = `${popW}px`;
      this.fontPopover.style.left = `${Math.round(inspRect.left - popW - 10)}px`;
      this.fontPopover.style.bottom = 'auto';
      this.fontPopover.style.top = `${Math.round(top)}px`;
      this.fontPopover.style.maxHeight = `${Math.round(maxH)}px`;
      return;
    }
    const left = Math.max(12, Math.min(rect.right - popW, vw - popW - 12));
    const spaceBelow = vh - rect.bottom - 14;
    const spaceAbove = rect.top - 14;
    const openAbove = spaceBelow < 260 && spaceAbove > spaceBelow;
    const maxH = Math.max(180, Math.min(390, openAbove ? spaceAbove : spaceBelow));

    this.fontPopover.style.width = `${popW}px`;
    this.fontPopover.style.left = `${Math.round(left)}px`;
    this.fontPopover.style.maxHeight = `${Math.round(maxH)}px`;
    if (openAbove) {
      this.fontPopover.style.top = 'auto';
      this.fontPopover.style.bottom = `${Math.round(vh - rect.top + 6)}px`;
    } else {
      this.fontPopover.style.bottom = 'auto';
      this.fontPopover.style.top = `${Math.round(rect.bottom + 6)}px`;
    }
  }

  _renderFontOptions(rawQuery) {
    const st = this.fontPickerState;
    if (!st) return;
    const q = String(rawQuery || '').trim();
    this.fontSearchClear.hidden = !q;
    const tokens = q.toLowerCase().split(/\s+/).filter(Boolean);
    const groups = [];

    if (!tokens.length) {
      if (!FONT_BY_VALUE.has(st.currentFont)) {
        groups.push({ label: '当前字体', items: [getFontMeta(st.currentFont)] });
      }
      const recents = loadRecentFonts().map(getFontMeta);
      if (recents.length) groups.push({ label: '最近使用', items: recents });
      for (const g of FONT_GROUPS) groups.push(g);
    } else {
      for (const g of FONT_GROUPS) {
        const hits = g.items.filter(item => matchFontQuery(item, tokens));
        if (hits.length) groups.push({ label: g.label, items: hits });
      }
    }

    const flatValues = [];
    const htmlParts = [];
    for (const g of groups) {
      htmlParts.push(`<div class="sse-font-group-label">${htmlText(g.label)}</div>`);
      for (const item of g.items) {
        const idx = flatValues.length;
        flatValues.push(item.value);
        const active = item.value === st.currentFont;
        htmlParts.push(`
          <button type="button" class="sse-font-option ${active ? 'is-active' : ''}" role="option"
            aria-selected="${active ? 'true' : 'false'}"
            data-opt-index="${idx}" data-font-value="${htmlText(item.value)}">
            <span class="sse-font-opt-main">
              <span class="sse-font-opt-name" style="font-family:${htmlText(fontPreviewCss(item.value))}">${htmlText(item.name)}</span>
              ${item.sub && item.sub !== item.name ? `<span class="sse-font-opt-sub">${htmlText(item.sub)}</span>` : ''}
            </span>
            <span class="sse-font-opt-check" aria-hidden="true">${active ? '<svg width="13" height="13" viewBox="0 0 14 14" fill="none"><path d="M2.8 7.3L5.6 10.1L11.2 4.3" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>' : ''}</span>
          </button>
        `);
      }
    }

    const exactExists = flatValues.some(v => v.toLowerCase() === q.toLowerCase());
    if (q && !exactExists && FONT_VALUE_RE.test(q)) {
      const idx = flatValues.length;
      flatValues.push(q);
      htmlParts.push(`
        <div class="sse-font-group-label">自定义本地字体</div>
        <button type="button" class="sse-font-option sse-font-custom" role="option" aria-selected="false"
          data-opt-index="${idx}" data-font-value="${htmlText(q)}">
          <span class="sse-font-opt-main">
            <span class="sse-font-opt-name" style="font-family:${htmlText(fontPreviewCss(q))}">使用「${htmlText(q)}」</span>
            <span class="sse-font-opt-sub">应用系统已安装的本地字体</span>
          </span>
          <span class="sse-font-opt-check" aria-hidden="true">↵</span>
        </button>
      `);
    }

    if (!htmlParts.length) {
      htmlParts.push('<div class="sse-font-empty">未找到匹配字体，可输入完整本地字体名应用</div>');
    }

    st.flatValues = flatValues;
    st.focusedIndex = tokens.length && flatValues.length ? 0 : -1;
    this.fontListEl.innerHTML = htmlParts.join('');
    if (st.focusedIndex >= 0) {
      this._setFontFocusedIndex(st.focusedIndex, { preview: false, scroll: false });
    }
  }

  _setFontFocusedIndex(index, { preview = false, scroll = false } = {}) {
    const st = this.fontPickerState;
    if (!st) return;
    st.focusedIndex = index;
    const opts = this.fontListEl.querySelectorAll('.sse-font-option');
    let focusedEl = null;
    for (const opt of opts) {
      const match = Number(opt.dataset.optIndex) === index;
      opt.classList.toggle('is-focused', match);
      if (match) focusedEl = opt;
    }
    if (scroll && focusedEl) focusedEl.scrollIntoView({ block: 'nearest' });
    if (preview && st.flatValues[index]) {
      st.previewedValue = st.flatValues[index];
      this.canvas.previewStyle(st.ids, { 'font-family': st.flatValues[index] });
    }
  }

  _commitFontChoice(value) {
    const st = this.fontPickerState;
    if (!st || !FONT_VALUE_RE.test(value)) return;
    const { ids } = st;
    recordRecentFont(value);
    this.closeFontPopover({ restore: true });
    this.canvas.applyStyle(ids, { 'font-family': value });
  }

  renderZoomHud() {
    if (!this.zoomValueEl) return;
    const scale = this.canvas.scale || 1;
    const pct = Math.round(scale * 100);
    this.zoomValueEl.textContent = `${pct}%`;
    const isFit = this.store.zoom === 'fit';
    this.zoomFitBtn?.classList.toggle('is-active', isFit);
    if (this.zoomOutBtn) this.zoomOutBtn.disabled = scale <= 0.255;
    if (this.zoomInBtn) this.zoomInBtn.disabled = scale >= 2.995;
    this.zoomMenu?.querySelectorAll('[data-zoom-preset]').forEach(btn => {
      const p = btn.dataset.zoomPreset;
      const active = p === 'fit' ? isFit : (!isFit && Math.abs(Number(p) - scale) < 0.015);
      btn.classList.toggle('is-active', active);
    });
  }

  renderAll(reason = 'state') {
    this.renderToolbar();
    this.renderZoomHud();
    if (['session', 'pages', 'history', 'slide-edit', 'page'].includes(reason)) {
      this.renderSlideList();
    }
    this.renderInspector();
  }

  renderToolbar() {
    const { session, busy } = this.store;
    if (!session) return;
    this.titleEl.textContent = session.title || '在线精修';
    this.nativeBadgeEl.hidden = !session.native;

    const summary = this.store.changeSummary();
    if (summary.hasChanges) {
      const parts = [];
      if (summary.totalOps) parts.push(`${summary.totalOps} 处画布修改`);
      if (summary.orderChanged) parts.push('页面编排已变更');
      this.badgeEl.hidden = false;
      this.badgeEl.textContent = '未保存 · ' + parts.join('，');
    } else {
      this.badgeEl.hidden = true;
    }

    const hasSel = this.store.selectedIds.size > 0;
    this.btnUndo.disabled = !this.store.canUndo();
    this.btnRedo.disabled = !this.store.canRedo();
    this.btnLayerFront.disabled = busy || !hasSel;
    this.btnLayerBack.disabled = busy || !hasSel;
    this.btnDup.disabled = busy || !hasSel;
    this.btnDel.disabled = busy || !hasSel;
    this.btnSnap.setAttribute('aria-pressed', String(this.store.snapEnabled));
    this.btnSave.disabled = busy || !summary.hasChanges;
    this.btnSaveLabel.textContent = this.store.busyMode === 'publishing' ? '正在发布新版…' : '保存并发布新版';
    this.btnClose.disabled = busy && this.store.busyMode === 'publishing';
  }

  flushPendingInputs() {
    if (!this.inspectorEl) return;
    const active = document.activeElement;
    if (active && this.inspectorEl.contains(active) && active.matches('input,select')) {
      active.blur();
    }
    const textArea = this.inspectorEl.querySelector('#sse-prop-text');
    if (textArea) {
      const selected = this.canvas.getSelectedElements();
      if (selected.length === 1 && localTag(selected[0]) === 'text') {
        const currentText = getElementTextValue(selected[0]);
        const nextText = textArea.value;
        if (nextText !== currentText && nextText.trim()) {
          const wrapCheck = this.inspectorEl.querySelector('#sse-prop-wrap');
          const wrapW = this.inspectorEl.querySelector('#sse-prop-wrap-w');
          this.canvas.applyTextEdit(selected[0].getAttribute('data-edit-id'), nextText, {
            wrap: Boolean(wrapCheck?.checked),
            maxWidth: Number(wrapW?.value) || null,
          });
        }
      }
    }
  }

  renderSlideList() {
    const pages = this.store.pages;
    const activeId = this.store.activeClientId;
    this.slideCountEl.textContent = `页面 (${pages.length})`;
    this.slidesEl.replaceChildren();

    pages.forEach((page, index) => {
      const card = document.createElement('div');
      card.className = 'sse-slide-card' + (page.clientId === activeId ? ' is-active' : '');
      card.draggable = !this.store.busy;
      card.dataset.index = String(index);
      card.dataset.clientId = page.clientId;

      card.innerHTML = `
        <div class="sse-slide-thumb-wrap">
          <img class="sse-slide-thumb" alt="第 ${index + 1} 页">
          <span class="sse-slide-num">${String(index + 1).padStart(2, '0')}</span>
          ${page.dirty ? '<span class="sse-slide-dirty" title="此页有未保存修改"></span>' : ''}
        </div>
        <div class="sse-slide-actions">
          <button type="button" class="sse-mini-btn" data-act="dup" title="复制本页">复制</button>
          <button type="button" class="sse-mini-btn is-danger" data-act="del" title="删除本页" ${pages.length <= 1 ? 'disabled' : ''}>删除</button>
        </div>
      `;
      card.querySelector('img').src = svgToDataUrl(page.svg);

      card.addEventListener('click', ev => {
        if (this.store.busy) return;
        const btn = ev.target.closest?.('button[data-act]');
        if (btn) {
          ev.stopPropagation();
          if (btn.dataset.act === 'dup') {
            this.store.duplicatePage(index);
            this.onStatus(`已复制第 ${index + 1} 页。`);
          } else if (btn.dataset.act === 'del') {
            if (this.store.deletePage(index)) this.onStatus(`已删除第 ${index + 1} 页（可用撤销恢复）。`);
          }
          return;
        }
        this.flushPendingInputs();
        this.store.selectPage(page.clientId);
      });

      card.addEventListener('dragstart', ev => {
        if (this.store.busy) { ev.preventDefault(); return; }
        this.dragSourceIndex = index;
        card.classList.add('is-dragging');
        ev.dataTransfer.effectAllowed = 'move';
        ev.dataTransfer.setData('text/plain', String(index));
      });
      card.addEventListener('dragend', () => {
        this.dragSourceIndex = -1;
        card.classList.remove('is-dragging');
        for (const el of this.slidesEl.querySelectorAll('.is-drop-before,.is-drop-after')) {
          el.classList.remove('is-drop-before', 'is-drop-after');
        }
      });
      card.addEventListener('dragover', ev => {
        if (this.dragSourceIndex < 0 || this.dragSourceIndex === index) return;
        ev.preventDefault();
        ev.dataTransfer.dropEffect = 'move';
        const rect = card.getBoundingClientRect();
        const after = ev.clientY > rect.top + rect.height / 2;
        card.classList.toggle('is-drop-before', !after);
        card.classList.toggle('is-drop-after', after);
      });
      card.addEventListener('dragleave', () => {
        card.classList.remove('is-drop-before', 'is-drop-after');
      });
      card.addEventListener('drop', ev => {
        ev.preventDefault();
        const from = this.dragSourceIndex;
        card.classList.remove('is-drop-before', 'is-drop-after');
        if (from < 0 || from === index) return;
        const rect = card.getBoundingClientRect();
        const after = ev.clientY > rect.top + rect.height / 2;
        let to = after ? index + 1 : index;
        if (from < to) to -= 1;
        to = Math.max(0, Math.min(this.store.pages.length - 1, to));
        if (from !== to) {
          this.store.reorderPage(from, to);
          this.onStatus(`已将第 ${from + 1} 页移至第 ${to + 1} 页。`);
        }
      });

      this.slidesEl.append(card);
    });
  }

  renderInspector() {
    this.closeActivePopovers({ restore: true });
    const box = this.inspectorEl;
    const page = this.store.activePage();
    if (!page) { box.replaceChildren(); return; }

    const selected = this.canvas.getSelectedElements();
    if (!selected.length) {
      this._renderCanvasOverview(box, page);
      return;
    }
    if (selected.length > 1) {
      this._renderMultiInspector(box, selected);
      return;
    }
    this._renderSingleInspector(box, selected[0]);
  }

  _renderCanvasOverview(container, page) {
    const idx = this.store.activeIndex();
    const notesText = page.notes ? htmlText(page.notes) : '<span class="sse-mute">本页暂无演讲备注。</span>';
    container.innerHTML = `
      <section class="sse-prop-section">
        <h4>当前页面</h4>
        <div class="sse-kv"><span>页码</span><strong>第 ${idx + 1} / ${this.store.pages.length} 页</strong></div>
        <div class="sse-kv"><span>画幅尺寸</span><strong>${Math.round(page.canvas.width)} × ${Math.round(page.canvas.height)} px</strong></div>
        <div class="sse-kv"><span>本页改动</span><strong>${page.ops.length} 处</strong></div>
      </section>
      <section class="sse-prop-section">
        <h4>操作提示</h4>
        <ul class="sse-tips">
          <li>单击画布元素可直接拖拽移动、8 点缩放</li>
          <li>双击文字直接原位编辑，支持自动折行</li>
          <li>双击图片可直接上传替换本地图片</li>
          <li>空白处拖动框选多选，右键拾取重叠图层</li>
          <li>左侧拖曳缩略图调整页序，支持复制与删页</li>
        </ul>
      </section>
      <section class="sse-prop-section">
        <h4>本页演讲备注</h4>
        <div class="sse-notes-preview">${notesText}</div>
      </section>
    `;
  }

  _renderMultiInspector(container, elements) {
    const ids = elements.map(el => el.getAttribute('data-edit-id'));
    const allText = elements.every(el => localTag(el) === 'text');
    container.innerHTML = `
      <section class="sse-prop-section">
        <h4>已多选 ${elements.length} 个对象</h4>
        <div class="sse-align-grid">
          <button type="button" class="sse-icon-btn" data-align="left" title="左对齐">左对齐</button>
          <button type="button" class="sse-icon-btn" data-align="center-x" title="水平居中">水平居中</button>
          <button type="button" class="sse-icon-btn" data-align="right" title="右对齐">右对齐</button>
          <button type="button" class="sse-icon-btn" data-align="top" title="顶对齐">顶对齐</button>
          <button type="button" class="sse-icon-btn" data-align="center-y" title="垂直居中">垂直居中</button>
          <button type="button" class="sse-icon-btn" data-align="bottom" title="底对齐">底对齐</button>
          <button type="button" class="sse-icon-btn" data-align="distribute-h" ${elements.length < 3 ? 'disabled' : ''}>水平分布</button>
          <button type="button" class="sse-icon-btn" data-align="distribute-v" ${elements.length < 3 ? 'disabled' : ''}>垂直分布</button>
        </div>
      </section>
      <section class="sse-prop-section">
        <h4>批量样式</h4>
        <div class="sse-stack-label">
          <span>统一填充色</span>
          ${buildColorFieldHtml({ id: 'sse-batch-fill', value: '#6B4EF5', ariaLabel: '统一填充色' })}
        </div>
        ${allText ? '<div class="sse-field-row"><label>统一字号<input type="number" id="sse-batch-size" min="6" max="300" placeholder="px"></label></div>' : ''}
      </section>
      <section class="sse-prop-section">
        <h4>批量操作</h4>
        <div class="sse-btn-row">
          <button type="button" class="btn" id="sse-m-dup">复制全部</button>
          <button type="button" class="btn is-danger" id="sse-m-del">删除全部</button>
        </div>
      </section>
    `;

    for (const btn of container.querySelectorAll('[data-align]')) {
      btn.onclick = () => this.canvas.alignSelection(btn.dataset.align);
    }
    wireColorField({
      container,
      id: 'sse-batch-fill',
      ids,
      attr: 'fill',
      label: '统一填充色',
      value: '#6B4EF5',
      picker: this.colorPicker,
      canvas: this.canvas,
    });
    const sizeInp = container.querySelector('#sse-batch-size');
    if (sizeInp) {
      sizeInp.onchange = e => {
        const v = Number(e.target.value);
        if (v >= 6 && v <= 300) this.canvas.applyStyle(ids, { 'font-size': v });
      };
    }
    container.querySelector('#sse-m-dup').onclick = () => this.canvas.duplicateSelection();
    container.querySelector('#sse-m-del').onclick = () => this.canvas.deleteSelection();
  }

  _renderSingleInspector(container, el) {
    const id = el.getAttribute('data-edit-id');
    const tag = localTag(el);
    const prot = el.getAttribute('data-studio-protected');
    const parentG = parentGroupOf(el, this.canvas.svg);
    const bbox = this.canvas.getRootBBox(el) || { x: 0, y: 0, width: 0, height: 0 };
    const cs = window.getComputedStyle(el);
    const imgEl = findImageInside(el);

    const sections = [];

    // 1. Header & Parent Group Picker
    sections.push(`
      <section class="sse-prop-section">
        <div class="sse-sel-head">
          <strong>${htmlText(elementTypeLabel(el))}</strong>
          ${parentG ? '<button type="button" class="sse-link-btn" id="sse-pick-parent">选中父级组</button>' : ''}
        </div>
        ${prot ? '<p class="sse-protect-note">已整体保护原生对象结构：支持拖移、等比缩放、调整图层与删除；如需修改内部数据，请下载 PPTX 或使用单页 AI 重做。</p>' : ''}
      </section>
    `);

    // 2. Position & Size
    sections.push(`
      <section class="sse-prop-section">
        <h4>位置与尺寸</h4>
        <div class="sse-geo-grid">
          <label>X<input type="number" id="sse-geo-x" value="${Math.round(bbox.x)}"></label>
          <label>Y<input type="number" id="sse-geo-y" value="${Math.round(bbox.y)}"></label>
          <label>宽<input type="number" id="sse-geo-w" min="8" value="${Math.round(bbox.width)}"></label>
          <label>高<input type="number" id="sse-geo-h" min="8" value="${Math.round(bbox.height)}"></label>
        </div>
      </section>
    `);

    // 3. Text Editor Panel
    if (tag === 'text' && !prot) {
      const textVal = getElementTextValue(el);
      const fontSize = Math.round(parseNum(el.getAttribute('font-size') || cs.fontSize, 18) * 10) / 10;
      const fillHex = normalizeColorHex(el.getAttribute('fill') || cs.fill) || '#14131A';
      const fontFamily = normalizeFontChoice(el.getAttribute('font-family') || cs.fontFamily || 'PingFang SC');
      const fontMeta = getFontMeta(fontFamily);
      const weight = String(el.getAttribute('font-weight') || cs.fontWeight || 'normal');
      const isBold = weight === 'bold' || Number(weight) >= 600;
      const isItalic = (el.getAttribute('font-style') || cs.fontStyle) === 'italic';
      const rawDeco = String(el.getAttribute('text-decoration') || cs.textDecorationLine || '').toLowerCase();
      const isUnderline = rawDeco.includes('underline');
      const isStrike = rawDeco.includes('line-through');
      const letterSpacing = Math.round(parseNum(el.getAttribute('letter-spacing') || cs.letterSpacing, 0) * 10) / 10;
      const anchor = el.getAttribute('text-anchor') || cs.textAnchor || 'start';
      const hasMulti = [...el.children].filter(ch => localTag(ch) === 'tspan').length > 1;

      sections.push(`
        <section class="sse-prop-section">
          <h4>文字内容</h4>
          <textarea id="sse-prop-text" rows="3" maxlength="4000">${htmlText(textVal)}</textarea>
          <div class="sse-wrap-row">
            <label class="sse-check"><input type="checkbox" id="sse-prop-wrap" ${hasMulti ? 'checked' : ''}> 按框宽自动换行</label>
            <label class="sse-inline-num">框宽<input type="number" id="sse-prop-wrap-w" min="40" max="2000" value="${Math.max(80, Math.round(bbox.width + 12))}"></label>
          </div>
          <button type="button" class="btn primary sse-full-btn" id="sse-apply-text">应用文字修改</button>
        </section>
        <section class="sse-prop-section">
          <h4>文字样式</h4>
          <div class="sse-stack-label">
            <span>字体</span>
            <button type="button" class="sse-font-trigger" id="sse-prop-font"
              aria-haspopup="listbox" aria-expanded="false"
              data-font-value="${htmlText(fontFamily)}"
              title="${htmlText(fontMeta.name)}${fontMeta.sub && fontMeta.sub !== fontMeta.name ? ' (' + fontMeta.sub + ')' : ''}">
              <span class="sse-font-trigger-name" style="font-family:${htmlText(fontPreviewCss(fontFamily))}">${htmlText(fontMeta.name)}</span>
              ${fontMeta.sub && fontMeta.sub !== fontMeta.name ? `<span class="sse-font-trigger-sub">${htmlText(fontMeta.sub)}</span>` : ''}
              <svg class="sse-font-chevron" width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true">
                <path d="M3 4.5L6 7.5L9 4.5" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
              </svg>
            </button>
          </div>
          <div class="sse-field-row">
            <label>字号 (px)
              <input type="number" id="sse-prop-fontsize" list="sse-fontsize-presets" min="6" max="300" step="1" value="${fontSize}">
              <datalist id="sse-fontsize-presets">${FONT_SIZE_PRESETS.map(n => `<option value="${n}"></option>`).join('')}</datalist>
            </label>
            <label>字间距 (px)<input type="number" id="sse-prop-spacing" min="-10" max="40" step="0.5" value="${letterSpacing}"></label>
          </div>
          <div class="sse-stack-label" style="margin-top:8px">
            <span>文字颜色</span>
            ${buildColorFieldHtml({ id: 'sse-prop-fill', value: fillHex.startsWith('#') ? fillHex : '#14131A', ariaLabel: '文字颜色' })}
          </div>
          <div class="sse-seg-row" aria-label="字符样式">
            <button type="button" class="sse-seg-btn ${isBold ? 'is-on' : ''}" id="sse-prop-bold" title="加粗"><b>B</b></button>
            <button type="button" class="sse-seg-btn ${isItalic ? 'is-on' : ''}" id="sse-prop-italic" title="斜体"><i>I</i></button>
            <button type="button" class="sse-seg-btn ${isUnderline ? 'is-on' : ''}" id="sse-prop-underline" title="下划线"><u>U</u></button>
            <button type="button" class="sse-seg-btn ${isStrike ? 'is-on' : ''}" id="sse-prop-strike" title="删除线"><s>S</s></button>
          </div>
          <div class="sse-seg-row" aria-label="对齐方式">
            <button type="button" class="sse-seg-btn ${anchor === 'start' ? 'is-on' : ''}" data-anchor="start" title="左对齐">左对齐</button>
            <button type="button" class="sse-seg-btn ${anchor === 'middle' ? 'is-on' : ''}" data-anchor="middle" title="居中对齐">居中</button>
            <button type="button" class="sse-seg-btn ${anchor === 'end' ? 'is-on' : ''}" data-anchor="end" title="右对齐">右对齐</button>
          </div>
        </section>
      `);
    }

    // 4. Image Panel
    if (imgEl && !prot) {
      const href = imgEl.getAttribute('href') || imgEl.getAttribute('xlink:href') || '';
      const par = (imgEl.getAttribute('preserveAspectRatio') || 'xMidYMid slice').trim();
      const isMeet = par.includes('meet');
      const opacity = Math.round(parseNum(el.getAttribute('opacity') || cs.opacity, 1) * 100);
      sections.push(`
        <section class="sse-prop-section">
          <h4>图片替换与适配</h4>
          ${href ? `<div class="sse-img-thumb-box"><img src="${htmlText(href)}" alt="当前图片"></div>` : ''}
          <button type="button" class="btn primary sse-full-btn" id="sse-btn-replace-img">上传替换本地图片</button>
          <div class="sse-seg-row" style="margin-top:8px">
            <button type="button" class="sse-seg-btn ${!isMeet ? 'is-on' : ''}" data-fit="slice">裁切铺满</button>
            <button type="button" class="sse-seg-btn ${isMeet ? 'is-on' : ''}" data-fit="meet">完整显示</button>
          </div>
          <label class="sse-range-label">透明度 <span>${opacity}%</span>
            <input type="range" id="sse-prop-opacity" min="0" max="100" value="${opacity}">
          </label>
        </section>
      `);
    }

    // 5. Shape / Card Appearance Panel
    if (!prot && tag !== 'text' && !imgEl) {
      const rawFill = el.getAttribute('fill') || cs.fill || 'none';
      const fillHex = normalizeColorHex(rawFill);
      const isNoFill = !rawFill || rawFill === 'none' || rawFill === 'transparent';
      const rawStroke = el.getAttribute('stroke') || cs.stroke || 'none';
      const strokeHex = normalizeColorHex(rawStroke);
      const isNoStroke = !rawStroke || rawStroke === 'none' || rawStroke === 'transparent';
      const strokeW = parseNum(el.getAttribute('stroke-width') || cs.strokeWidth, 0);
      const opacity = Math.round(parseNum(el.getAttribute('opacity') || cs.opacity, 1) * 100);
      const rx = tag === 'rect' ? parseNum(el.getAttribute('rx'), 0) : null;

      sections.push(`
        <section class="sse-prop-section">
          <h4>外观样式</h4>
          ${tag !== 'g' ? `
          <div class="sse-stack-label">
            <span>填充色</span>
            ${buildColorFieldHtml({
              id: 'sse-prop-fill',
              value: fillHex.startsWith('#') ? fillHex : '#FFFFFF',
              isNone: isNoFill,
              allowNone: true,
              ariaLabel: '填充色',
            })}
          </div>
          <div class="sse-stack-label" style="margin-top:8px">
            <span>描边色</span>
            ${buildColorFieldHtml({
              id: 'sse-prop-stroke',
              value: strokeHex.startsWith('#') ? strokeHex : '#D0C8E8',
              isNone: isNoStroke,
              allowNone: true,
              ariaLabel: '描边色',
            })}
          </div>
          <div class="sse-field-row">
            <label>描边宽<input type="number" id="sse-prop-strokew" min="0" max="50" step="0.5" value="${strokeW}"></label>
            ${rx !== null ? `<label>圆角<input type="number" id="sse-prop-rx" min="0" max="200" step="1" value="${rx}"></label>` : ''}
          </div>` : ''}
          <label class="sse-range-label">透明度 <span>${opacity}%</span>
            <input type="range" id="sse-prop-opacity" min="0" max="100" value="${opacity}">
          </label>
        </section>
      `);
    }

    // 6. Layer & Actions
    sections.push(`
      <section class="sse-prop-section">
        <h4>图层与操作</h4>
        <div class="sse-align-grid">
          <button type="button" class="sse-icon-btn" data-layer="front">置顶</button>
          <button type="button" class="sse-icon-btn" data-layer="forward">上移一层</button>
          <button type="button" class="sse-icon-btn" data-layer="backward">下移一层</button>
          <button type="button" class="sse-icon-btn" data-layer="back">置底</button>
        </div>
        <div class="sse-btn-row" style="margin-top:8px">
          <button type="button" class="btn" id="sse-s-dup" ${prot ? 'disabled' : ''}>复制</button>
          <button type="button" class="btn is-danger" id="sse-s-del">删除</button>
        </div>
      </section>
    `);

    container.innerHTML = sections.join('');

    // Wire events
    const parentBtn = container.querySelector('#sse-pick-parent');
    if (parentBtn) parentBtn.onclick = () => this.canvas.selectParentGroup();

    const commitGeo = () => {
      const gx = Number(container.querySelector('#sse-geo-x').value);
      const gy = Number(container.querySelector('#sse-geo-y').value);
      const gw = Number(container.querySelector('#sse-geo-w').value);
      const gh = Number(container.querySelector('#sse-geo-h').value);
      if ([gx, gy, gw, gh].every(Number.isFinite) && gw >= 8 && gh >= 8) {
        this.canvas.setNumericGeometry(id, { x: gx, y: gy, width: gw, height: gh });
      }
    };
    for (const sel of ['#sse-geo-x', '#sse-geo-y', '#sse-geo-w', '#sse-geo-h']) {
      container.querySelector(sel).onchange = commitGeo;
    }

    if (tag === 'text' && !prot) {
      const textArea = container.querySelector('#sse-prop-text');
      const wrapCheck = container.querySelector('#sse-prop-wrap');
      const wrapW = container.querySelector('#sse-prop-wrap-w');
      const applyText = () => {
        const val = textArea.value;
        if (!val.trim()) { this.onStatus('文字不能为空。'); return; }
        this.canvas.applyTextEdit(id, val, {
          wrap: wrapCheck.checked,
          maxWidth: Number(wrapW.value) || null,
        });
      };
      container.querySelector('#sse-apply-text').onclick = applyText;
      const fontBtn = container.querySelector('#sse-prop-font');
      const currentFont = fontBtn.dataset.fontValue || 'PingFang SC';
      fontBtn.onclick = ev => {
        ev.stopPropagation();
        this.openFontPopover({ ids: [id], currentFont, triggerEl: fontBtn });
      };
      fontBtn.addEventListener('keydown', ev => {
        if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
          ev.preventDefault();
          this.openFontPopover({ ids: [id], currentFont, triggerEl: fontBtn });
        }
      });
      container.querySelector('#sse-prop-fontsize').onchange = e => {
        const v = Number(e.target.value);
        if (v >= 6 && v <= 300) this.canvas.applyStyle([id], { 'font-size': v });
      };
      container.querySelector('#sse-prop-spacing').onchange = e => {
        const v = Number(e.target.value);
        if (Number.isFinite(v) && v >= -10 && v <= 40) this.canvas.applyStyle([id], { 'letter-spacing': v });
      };
      const fillHexVal = container.querySelector('#sse-prop-fill')?.dataset.colorValue || '#14131A';
      wireColorField({
        container,
        id: 'sse-prop-fill',
        ids: [id],
        attr: 'fill',
        label: '文字颜色',
        value: fillHexVal,
        picker: this.colorPicker,
        canvas: this.canvas,
      });
      container.querySelector('#sse-prop-bold').onclick = () => {
        const curW = String(el.getAttribute('font-weight') || window.getComputedStyle(el).fontWeight || 'normal');
        const nextW = (curW === 'bold' || Number(curW) >= 600) ? 'normal' : '700';
        this.canvas.applyStyle([id], { 'font-weight': nextW });
      };
      container.querySelector('#sse-prop-italic').onclick = () => {
        const curS = el.getAttribute('font-style') || window.getComputedStyle(el).fontStyle;
        this.canvas.applyStyle([id], { 'font-style': curS === 'italic' ? 'normal' : 'italic' });
      };
      container.querySelector('#sse-prop-underline').onclick = () => {
        const cur = String(el.getAttribute('text-decoration') || window.getComputedStyle(el).textDecorationLine || '').toLowerCase();
        this.canvas.applyStyle([id], { 'text-decoration': cur.includes('underline') ? 'none' : 'underline' });
      };
      container.querySelector('#sse-prop-strike').onclick = () => {
        const cur = String(el.getAttribute('text-decoration') || window.getComputedStyle(el).textDecorationLine || '').toLowerCase();
        this.canvas.applyStyle([id], { 'text-decoration': cur.includes('line-through') ? 'none' : 'line-through' });
      };
      for (const btn of container.querySelectorAll('[data-anchor]')) {
        btn.onclick = () => this.canvas.applyStyle([id], { 'text-anchor': btn.dataset.anchor });
      }
    }

    if (imgEl && !prot) {
      const imgTargetId = imgEl.getAttribute('data-edit-id') || id;
      container.querySelector('#sse-btn-replace-img').onclick = () => this.onReplaceImage?.(imgTargetId);
      for (const btn of container.querySelectorAll('[data-fit]')) {
        btn.onclick = () => this.canvas.applyStyle([imgTargetId], { preserveAspectRatio: `xMidYMid ${btn.dataset.fit}` });
      }
    }

    if (!prot && tag !== 'text' && !imgEl && tag !== 'g') {
      const fillBtn = container.querySelector('#sse-prop-fill');
      const fillVal = fillBtn?.dataset.colorValue || 'none';
      wireColorField({
        container,
        id: 'sse-prop-fill',
        ids: [id],
        attr: 'fill',
        label: '填充色',
        value: fillVal === 'none' ? '#FFFFFF' : fillVal,
        isNone: fillVal === 'none',
        allowNone: true,
        picker: this.colorPicker,
        canvas: this.canvas,
      });
      const strokeBtn = container.querySelector('#sse-prop-stroke');
      const strokeVal = strokeBtn?.dataset.colorValue || 'none';
      wireColorField({
        container,
        id: 'sse-prop-stroke',
        ids: [id],
        attr: 'stroke',
        label: '描边色',
        value: strokeVal === 'none' ? '#D0C8E8' : strokeVal,
        isNone: strokeVal === 'none',
        allowNone: true,
        picker: this.colorPicker,
        canvas: this.canvas,
      });
    }
    const strokeWInput = container.querySelector('#sse-prop-strokew');
    if (strokeWInput) {
      strokeWInput.onchange = e => {
        const v = Number(e.target.value);
        if (v >= 0 && v <= 50) this.canvas.applyStyle([id], { 'stroke-width': v });
      };
    }
    const rxInput = container.querySelector('#sse-prop-rx');
    if (rxInput) {
      rxInput.onchange = e => {
        const v = Number(e.target.value);
        if (v >= 0 && v <= 200) this.canvas.applyStyle([id], { rx: v, ry: v });
      };
    }
    const opacityInput = container.querySelector('#sse-prop-opacity');
    if (opacityInput) {
      opacityInput.oninput = e => {
        const span = opacityInput.parentElement?.querySelector('span');
        if (span) span.textContent = `${e.target.value}%`;
      };
      opacityInput.onchange = e => {
        const v = Math.max(0, Math.min(1, Number(e.target.value) / 100));
        this.canvas.applyStyle([id], { opacity: Math.round(v * 100) / 100 });
      };
    }

    for (const btn of container.querySelectorAll('[data-layer]')) {
      btn.onclick = () => this.canvas.reorderLayer(btn.dataset.layer);
    }
    container.querySelector('#sse-s-dup').onclick = () => this.canvas.duplicateSelection();
    container.querySelector('#sse-s-del').onclick = () => this.canvas.deleteSelection();
  }
}

export { EditorPanel };

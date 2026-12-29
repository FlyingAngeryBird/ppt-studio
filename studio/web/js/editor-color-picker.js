// Studio color picker popover: slide document palette, curated presentation swatches,
// recent colors, interactive 2D SV + Hue canvas, HEX input, EyeDropper and live preview.

import { htmlText } from './utils.js';

const RECENT_COLORS_KEY = 'ppt-studio-editor-recent-colors';
const HEX6_RE = /^#[0-9A-F]{6}$/;

// 9 harmonious presentation columns × 5 luminance tiers (light -> dark)
const PALETTE_ROWS = [
  ['#FFFFFF', '#F3F0FF', '#EFF6FF', '#ECFEFF', '#ECFDF5', '#FFFBEB', '#FFF7ED', '#FEF2F2', '#FDF2F8'],
  ['#E5E7EB', '#DDD6FE', '#BFDBFE', '#A5F3FC', '#A7F3D0', '#FDE68A', '#FED7AA', '#FECACA', '#FBCFE8'],
  ['#9CA3AF', '#8B5CF6', '#3B82F6', '#06B6D4', '#10B981', '#F59E0B', '#F97316', '#EF4444', '#EC4899'],
  ['#4B5563', '#6B4EF5', '#2563EB', '#0891B2', '#059669', '#D97706', '#EA580C', '#DC2626', '#DB2777'],
  ['#14131A', '#3B258A', '#1E3A8A', '#164E63', '#064E3B', '#78350F', '#7C2D12', '#7F1D1D', '#831843'],
];

const EYEDROPPER_ICON = `<svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden="true">
  <path d="M10.4 2.6a1.9 1.9 0 0 1 2.7 2.7l-1.4 1.4.8.8-1 1-1-.9-4.7 4.7a2.1 2.1 0 0 1-1.1.57l-1.7.33.33-1.7a2.1 2.1 0 0 1 .57-1.1l4.7-4.7-.9-1 1-1 .8.8 1.4-1.4Z" stroke="currentColor" stroke-width="1.35" stroke-linejoin="round"/>
</svg>`;

export function parseHexInput(raw) {
  const s = String(raw || '').trim().replace(/^#/, '');
  if (/^[0-9a-f]{3}$/i.test(s)) {
    return ('#' + s[0] + s[0] + s[1] + s[1] + s[2] + s[2]).toUpperCase();
  }
  if (/^[0-9a-f]{6}$/i.test(s)) {
    return ('#' + s).toUpperCase();
  }
  return null;
}

function hexToHsv(hex) {
  const clean = parseHexInput(hex) || '#6B4EF5';
  const r = parseInt(clean.slice(1, 3), 16) / 255;
  const g = parseInt(clean.slice(3, 5), 16) / 255;
  const b = parseInt(clean.slice(5, 7), 16) / 255;
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const d = max - min;
  let h = 0;
  if (d > 1e-6) {
    if (max === r) h = ((g - b) / d) % 6;
    else if (max === g) h = (b - r) / d + 2;
    else h = (r - g) / d + 4;
    h = Math.round(h * 60);
    if (h < 0) h += 360;
  }
  const s = max === 0 ? 0 : d / max;
  const v = max;
  return { h, s, v };
}

function hsvToHex(h, s, v) {
  const hh = ((h % 360) + 360) % 360;
  const c = v * s;
  const x = c * (1 - Math.abs(((hh / 60) % 2) - 1));
  const m = v - c;
  let r = 0; let g = 0; let b = 0;
  if (hh < 60) [r, g, b] = [c, x, 0];
  else if (hh < 120) [r, g, b] = [x, c, 0];
  else if (hh < 180) [r, g, b] = [0, c, x];
  else if (hh < 240) [r, g, b] = [0, x, c];
  else if (hh < 300) [r, g, b] = [x, 0, c];
  else [r, g, b] = [c, 0, x];
  const toHex = n => Math.round((n + m) * 255).toString(16).padStart(2, '0').toUpperCase();
  return `#${toHex(r)}${toHex(g)}${toHex(b)}`;
}

function loadRecentColors() {
  try {
    const raw = JSON.parse(localStorage.getItem(RECENT_COLORS_KEY) || '[]');
    if (!Array.isArray(raw)) return [];
    return raw.filter(v => typeof v === 'string' && HEX6_RE.test(v)).slice(0, 9);
  } catch {
    return [];
  }
}

function recordRecentColor(hex) {
  const clean = parseHexInput(hex);
  if (!clean) return;
  try {
    const next = [clean, ...loadRecentColors().filter(v => v !== clean)].slice(0, 9);
    localStorage.setItem(RECENT_COLORS_KEY, JSON.stringify(next));
  } catch {}
}

export function buildColorFieldHtml({
  id,
  value = '#14131A',
  isNone = false,
  allowNone = false,
  compact = false,
  ariaLabel = '选择颜色',
}) {
  const hex = parseHexInput(value) || '#14131A';
  const displayHex = isNone ? '' : hex;
  const hasEyeDropper = typeof window !== 'undefined' && typeof window.EyeDropper === 'function';
  return `
    <div class="sse-color-field ${compact ? 'is-compact' : ''} ${isNone ? 'is-none' : ''}" data-color-wrap="${htmlText(id)}">
      <button type="button" class="sse-color-swatch-btn" id="${htmlText(id)}"
        aria-haspopup="dialog" aria-expanded="false" aria-label="${htmlText(ariaLabel)}"
        data-color-value="${htmlText(isNone ? 'none' : hex)}"
        title="${isNone ? '当前无色 · 点击选色' : `${hex} · 点击展开调色板`}">
        <span class="sse-color-chip ${isNone ? 'is-none' : ''}" style="--swatch:${htmlText(isNone ? 'transparent' : hex)}"></span>
      </button>
      <input type="text" class="sse-color-hex" data-color-hex-for="${htmlText(id)}"
        value="${htmlText(displayHex)}" placeholder="${isNone ? '无颜色' : '#000000'}"
        maxlength="7" spellcheck="false" autocomplete="off" aria-label="${htmlText(ariaLabel)}色值">
      ${hasEyeDropper && !compact ? `<button type="button" class="sse-color-tool-btn" data-color-dropper-for="${htmlText(id)}" title="屏幕吸管取色" aria-label="吸管取色">${EYEDROPPER_ICON}</button>` : ''}
      ${allowNone ? `<button type="button" class="sse-color-none-btn ${isNone ? 'is-on' : ''}" data-color-none-for="${htmlText(id)}" title="设为无色">无</button>` : ''}
    </div>
  `;
}

export class EditorColorPicker {
  constructor({ root, inspectorEl, canvas }) {
    this.root = root;
    this.inspectorEl = inspectorEl;
    this.canvas = canvas;
    this.popover = null;
    this.state = null;
    this._hsv = { h: 250, s: 0.68, v: 0.96 };
    this._initDom();
    this._bindGlobal();
  }

  _initDom() {
    const pop = document.createElement('div');
    pop.id = 'sse-color-popover';
    pop.className = 'sse-color-popover';
    pop.hidden = true;
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', '调色板');
    const hasEyeDropper = typeof window !== 'undefined' && typeof window.EyeDropper === 'function';
    pop.innerHTML = `
      <div class="sse-cp-head">
        <span class="sse-cp-title" id="sse-cp-title">文字颜色</span>
        <div class="sse-cp-head-actions">
          <button type="button" class="sse-cp-clear-btn" id="sse-cp-none" hidden>设为无色</button>
          <button type="button" class="sse-cp-close" id="sse-cp-close" aria-label="关闭调色板">×</button>
        </div>
      </div>
      <div class="sse-cp-body">
        <div class="sse-cp-section" id="sse-cp-doc-sec" hidden>
          <div class="sse-cp-label">本页配色</div>
          <div class="sse-cp-row" id="sse-cp-doc-row"></div>
        </div>
        <div class="sse-cp-section">
          <div class="sse-cp-label">主题标准色</div>
          <div class="sse-cp-matrix" id="sse-cp-matrix"></div>
        </div>
        <div class="sse-cp-section" id="sse-cp-recent-sec" hidden>
          <div class="sse-cp-label">最近使用</div>
          <div class="sse-cp-row" id="sse-cp-recent-row"></div>
        </div>
        <div class="sse-cp-section">
          <div class="sse-cp-label">自定义调色</div>
          <div class="sse-cp-sv" id="sse-cp-sv" aria-label="饱和度与明度">
            <div class="sse-cp-sv-thumb" id="sse-cp-sv-thumb"></div>
          </div>
          <div class="sse-cp-hue" id="sse-cp-hue" aria-label="色相">
            <div class="sse-cp-hue-thumb" id="sse-cp-hue-thumb"></div>
          </div>
          <div class="sse-cp-hex-bar">
            <span class="sse-cp-live-dot" id="sse-cp-live-dot"></span>
            <span class="sse-cp-hash">#</span>
            <input type="text" class="sse-cp-hex-input" id="sse-cp-hex" maxlength="7" spellcheck="false" autocomplete="off" aria-label="HEX 色值">
            ${hasEyeDropper ? `<button type="button" class="sse-cp-dropper" id="sse-cp-dropper" title="屏幕吸管取色" aria-label="吸管取色">${EYEDROPPER_ICON}<span>取色</span></button>` : ''}
          </div>
        </div>
      </div>
    `;
    this.root.append(pop);
    this.popover = pop;
    this.titleEl = pop.querySelector('#sse-cp-title');
    this.noneBtn = pop.querySelector('#sse-cp-none');
    this.closeBtn = pop.querySelector('#sse-cp-close');
    this.docSec = pop.querySelector('#sse-cp-doc-sec');
    this.docRow = pop.querySelector('#sse-cp-doc-row');
    this.matrixEl = pop.querySelector('#sse-cp-matrix');
    this.recentSec = pop.querySelector('#sse-cp-recent-sec');
    this.recentRow = pop.querySelector('#sse-cp-recent-row');
    this.svEl = pop.querySelector('#sse-cp-sv');
    this.svThumb = pop.querySelector('#sse-cp-sv-thumb');
    this.hueEl = pop.querySelector('#sse-cp-hue');
    this.hueThumb = pop.querySelector('#sse-cp-hue-thumb');
    this.liveDot = pop.querySelector('#sse-cp-live-dot');
    this.hexInput = pop.querySelector('#sse-cp-hex');
    this.dropperBtn = pop.querySelector('#sse-cp-dropper');

    this._renderStaticMatrix();
    this._bindPopoverEvents();
  }

  _renderStaticMatrix() {
    this.matrixEl.innerHTML = PALETTE_ROWS.flat().map(hex => `
      <button type="button" class="sse-cp-swatch" data-cp-hex="${hex}" style="--sw:${hex}" title="${hex}" aria-label="${hex}"></button>
    `).join('');
  }

  _bindGlobal() {
    document.addEventListener('pointerdown', ev => {
      if (!this.isOpen()) return;
      const wrap = this.state?.triggerEl?.closest?.('[data-color-wrap]') || this.state?.triggerEl;
      if (!this.popover.contains(ev.target) && !wrap?.contains(ev.target)) {
        this.close({ restore: true });
      }
    });
    window.addEventListener('resize', () => {
      if (this.isOpen()) this._position();
    });
    this.inspectorEl?.addEventListener('scroll', () => {
      if (this.isOpen()) this._position();
    });
  }

  _bindPopoverEvents() {
    this.closeBtn.onclick = () => this.close({ restore: true, refocus: true });
    this.noneBtn.onclick = () => this._commit('none');

    const handleSwatchHover = ev => {
      const btn = ev.target.closest('[data-cp-hex]');
      if (!btn || !this.state) return;
      const hex = btn.dataset.cpHex;
      if (hex && hex !== this.state.previewHex) {
        this.state.previewHex = hex;
        this._syncLivePreview(hex);
        this.canvas.previewStyle(this.state.ids, { [this.state.attr]: hex });
      }
    };
    const handleSwatchLeave = () => {
      if (!this.state || this.state.dragging) return;
      this.state.previewHex = null;
      this.canvas.clearStylePreview();
      this._syncLivePreview(this.state.currentHex);
    };
    const handleSwatchClick = ev => {
      const btn = ev.target.closest('[data-cp-hex]');
      if (!btn || !this.state) return;
      this._commit(btn.dataset.cpHex);
    };

    for (const container of [this.docRow, this.matrixEl, this.recentRow]) {
      container.addEventListener('pointermove', handleSwatchHover);
      container.addEventListener('mouseleave', handleSwatchLeave);
      container.addEventListener('click', handleSwatchClick);
    }

    // 2D Saturation / Value drag
    this.svEl.addEventListener('pointerdown', ev => {
      if (!this.state) return;
      ev.preventDefault();
      this.svEl.setPointerCapture?.(ev.pointerId);
      this.state.dragging = true;
      const updateFromEvent = e => {
        const rect = this.svEl.getBoundingClientRect();
        const s = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
        const v = Math.max(0, Math.min(1, 1 - (e.clientY - rect.top) / Math.max(1, rect.height)));
        this._hsv.s = s;
        this._hsv.v = v;
        const hex = hsvToHex(this._hsv.h, this._hsv.s, this._hsv.v);
        this._renderHsvUi(hex);
        this.canvas.previewStyle(this.state.ids, { [this.state.attr]: hex });
      };
      updateFromEvent(ev);
      const onMove = e => updateFromEvent(e);
      const onUp = e => {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        window.removeEventListener('pointercancel', onUp);
        if (!this.state) return;
        this.state.dragging = false;
        const hex = hsvToHex(this._hsv.h, this._hsv.s, this._hsv.v);
        this._commit(hex, { keepOpen: true });
      };
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
      window.addEventListener('pointercancel', onUp);
    });

    // Hue bar drag
    this.hueEl.addEventListener('pointerdown', ev => {
      if (!this.state) return;
      ev.preventDefault();
      this.hueEl.setPointerCapture?.(ev.pointerId);
      this.state.dragging = true;
      const updateFromEvent = e => {
        const rect = this.hueEl.getBoundingClientRect();
        const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
        this._hsv.h = Math.round(ratio * 360) % 360;
        const hex = hsvToHex(this._hsv.h, this._hsv.s, this._hsv.v);
        this._renderHsvUi(hex);
        this.canvas.previewStyle(this.state.ids, { [this.state.attr]: hex });
      };
      updateFromEvent(ev);
      const onMove = e => updateFromEvent(e);
      const onUp = () => {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        window.removeEventListener('pointercancel', onUp);
        if (!this.state) return;
        this.state.dragging = false;
        const hex = hsvToHex(this._hsv.h, this._hsv.s, this._hsv.v);
        this._commit(hex, { keepOpen: true });
      };
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
      window.addEventListener('pointercancel', onUp);
    });

    this.hexInput.addEventListener('keydown', ev => {
      if (ev.key === 'Escape') {
        ev.preventDefault();
        ev.stopPropagation();
        this.close({ restore: true, refocus: true });
        return;
      }
      if (ev.key === 'Enter') {
        ev.preventDefault();
        const hex = parseHexInput(this.hexInput.value);
        if (hex) this._commit(hex);
      }
    });
    this.hexInput.addEventListener('input', () => {
      const hex = parseHexInput(this.hexInput.value);
      if (hex && this.state) {
        this._hsv = hexToHsv(hex);
        this._renderHsvUi(hex, { skipInput: true });
        this.canvas.previewStyle(this.state.ids, { [this.state.attr]: hex });
      }
    });
    this.hexInput.addEventListener('change', () => {
      const hex = parseHexInput(this.hexInput.value);
      if (hex && this.state) this._commit(hex, { keepOpen: true });
    });

    if (this.dropperBtn) {
      this.dropperBtn.onclick = async () => {
        if (!this.state || typeof window.EyeDropper !== 'function') return;
        try {
          const picked = await new window.EyeDropper().open();
          const hex = parseHexInput(picked?.sRGBHex);
          if (hex) this._commit(hex);
        } catch {}
      };
    }
  }

  isOpen() {
    return Boolean(this.popover && !this.popover.hidden && this.state);
  }

  open({ ids, attr = 'fill', label = '颜色', currentValue = '#14131A', allowNone = false, triggerEl }) {
    if (this.isOpen() && this.state.triggerEl === triggerEl) {
      this.close({ restore: true, refocus: true });
      return;
    }
    this.close({ restore: true });
    const isNone = !currentValue || currentValue === 'none' || currentValue === 'transparent';
    const currentHex = isNone ? '#6B4EF5' : (parseHexInput(currentValue) || '#14131A');
    this.state = {
      ids,
      attr,
      label,
      allowNone,
      currentValue: isNone ? 'none' : currentHex,
      currentHex,
      triggerEl,
      previewHex: null,
      dragging: false,
    };
    this._hsv = hexToHsv(currentHex);

    this.titleEl.textContent = label;
    this.noneBtn.hidden = !allowNone;
    this.noneBtn.classList.toggle('is-active', isNone);
    triggerEl.setAttribute('aria-expanded', 'true');
    triggerEl.closest('[data-color-wrap]')?.classList.add('is-open');

    this._renderDynamicRows();
    this._renderHsvUi(currentHex);
    this._markActiveSwatches(isNone ? '' : currentHex);

    this.popover.hidden = false;
    this._position();
  }

  close({ restore = true, refocus = false } = {}) {
    if (restore) this.canvas?.clearStylePreview();
    const triggerEl = this.state?.triggerEl;
    if (triggerEl?.isConnected) {
      triggerEl.setAttribute('aria-expanded', 'false');
      triggerEl.closest('[data-color-wrap]')?.classList.remove('is-open');
    }
    this.state = null;
    if (this.popover) this.popover.hidden = true;
    if (refocus && triggerEl?.isConnected) triggerEl.focus();
  }

  _renderDynamicRows() {
    const docColors = this.canvas?.extractSlideColors?.(9) || [];
    if (docColors.length) {
      this.docSec.hidden = false;
      this.docRow.innerHTML = docColors.map(hex => `
        <button type="button" class="sse-cp-swatch" data-cp-hex="${hex}" style="--sw:${hex}" title="本页配色 ${hex}" aria-label="${hex}"></button>
      `).join('');
    } else {
      this.docSec.hidden = true;
      this.docRow.replaceChildren();
    }

    const recents = loadRecentColors();
    if (recents.length) {
      this.recentSec.hidden = false;
      this.recentRow.innerHTML = recents.map(hex => `
        <button type="button" class="sse-cp-swatch" data-cp-hex="${hex}" style="--sw:${hex}" title="最近使用 ${hex}" aria-label="${hex}"></button>
      `).join('');
    } else {
      this.recentSec.hidden = true;
      this.recentRow.replaceChildren();
    }
  }

  _markActiveSwatches(activeHex) {
    for (const sw of this.popover.querySelectorAll('.sse-cp-swatch')) {
      sw.classList.toggle('is-active', Boolean(activeHex) && sw.dataset.cpHex === activeHex);
    }
  }

  _syncLivePreview(hex) {
    const clean = parseHexInput(hex) || '#14131A';
    this.liveDot.style.background = clean;
    this.hexInput.value = clean.slice(1);
  }

  _renderHsvUi(hex, { skipInput = false } = {}) {
    const pureHue = hsvToHex(this._hsv.h, 1, 1);
    this.svEl.style.background = pureHue;
    this.svThumb.style.left = `${Math.round(this._hsv.s * 1000) / 10}%`;
    this.svThumb.style.top = `${Math.round((1 - this._hsv.v) * 1000) / 10}%`;
    this.svThumb.style.background = hex;
    this.hueThumb.style.left = `${Math.round((this._hsv.h / 360) * 1000) / 10}%`;
    this.hueThumb.style.background = pureHue;
    this.liveDot.style.background = hex;
    if (!skipInput) this.hexInput.value = hex.slice(1);
  }

  _position() {
    if (!this.isOpen()) return;
    const trigger = this.state.triggerEl;
    if (!trigger?.isConnected) {
      this.close({ restore: true });
      return;
    }
    const anchor = trigger.closest('[data-color-wrap]') || trigger;
    const rect = anchor.getBoundingClientRect();
    const inspRect = this.inspectorEl?.getBoundingClientRect();
    if (inspRect && (rect.bottom < inspRect.top || rect.top > inspRect.bottom)) {
      this.close({ restore: true });
      return;
    }
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const popW = Math.min(266, vw - 24);
    // Prefer docking neatly to the left of the inspector panel when space allows so the whole inspector stays clear;
    // otherwise align right edge under/above the trigger.
    const canDockLeft = inspRect && inspRect.left - popW - 14 >= 12;
    let left;
    let top;
    let maxH;
    if (canDockLeft) {
      left = inspRect.left - popW - 10;
      const desiredH = 490;
      top = Math.max(12, Math.min(rect.top - 110, vh - desiredH - 12));
      maxH = Math.min(desiredH, vh - top - 12);
      this.popover.style.bottom = 'auto';
      this.popover.style.top = `${Math.round(top)}px`;
    } else {
      left = Math.max(12, Math.min(rect.right - popW, vw - popW - 12));
      const spaceBelow = vh - rect.bottom - 14;
      const spaceAbove = rect.top - 14;
      const openAbove = spaceBelow < 280 && spaceAbove > spaceBelow;
      maxH = Math.max(220, Math.min(430, openAbove ? spaceAbove : spaceBelow));
      if (openAbove) {
        this.popover.style.top = 'auto';
        this.popover.style.bottom = `${Math.round(vh - rect.top + 6)}px`;
      } else {
        this.popover.style.bottom = 'auto';
        this.popover.style.top = `${Math.round(rect.bottom + 6)}px`;
      }
    }
    this.popover.style.width = `${popW}px`;
    this.popover.style.left = `${Math.round(left)}px`;
    this.popover.style.maxHeight = `${Math.round(maxH)}px`;
  }

  _commit(value, { keepOpen = false } = {}) {
    if (!this.state) return;
    const { ids, attr, label, allowNone } = this.state;
    const nextVal = value === 'none' ? 'none' : parseHexInput(value);
    if (!nextVal) return;
    if (nextVal !== 'none') recordRecentColor(nextVal);
    // Remember trigger id so if keepOpen is requested after inspector re-render we can smoothly re-anchor
    const triggerId = this.state.triggerEl?.id;
    this.close({ restore: true });
    this.canvas.applyStyle(ids, { [attr]: nextVal });
    if (keepOpen && triggerId) {
      const nextTrigger = this.inspectorEl?.querySelector(`#${CSS.escape(triggerId)}`);
      if (nextTrigger) {
        this.open({ ids, attr, label, currentValue: nextVal, allowNone, triggerEl: nextTrigger });
      }
    }
  }
}

export function wireColorField({ container, id, ids, attr, label, value, isNone = false, allowNone = false, picker, canvas }) {
  const swatchBtn = container.querySelector(`#${CSS.escape(id)}`);
  const hexInput = container.querySelector(`[data-color-hex-for="${CSS.escape(id)}"]`);
  const dropperBtn = container.querySelector(`[data-color-dropper-for="${CSS.escape(id)}"]`);
  const noneBtn = container.querySelector(`[data-color-none-for="${CSS.escape(id)}"]`);
  if (!swatchBtn) return;

  swatchBtn.onclick = ev => {
    ev.stopPropagation();
    picker.open({
      ids,
      attr,
      label,
      currentValue: isNone ? 'none' : value,
      allowNone,
      triggerEl: swatchBtn,
    });
  };

  if (hexInput) {
    const commitHex = () => {
      const parsed = parseHexInput(hexInput.value);
      if (parsed) {
        recordRecentColor(parsed);
        canvas.applyStyle(ids, { [attr]: parsed });
      } else {
        hexInput.value = isNone ? '' : (parseHexInput(value) || '');
      }
    };
    hexInput.onchange = commitHex;
    hexInput.onkeydown = ev => {
      if (ev.key === 'Enter') {
        ev.preventDefault();
        commitHex();
        hexInput.blur();
      }
    };
  }

  if (dropperBtn) {
    dropperBtn.onclick = async ev => {
      ev.stopPropagation();
      if (typeof window.EyeDropper !== 'function') return;
      try {
        const picked = await new window.EyeDropper().open();
        const hex = parseHexInput(picked?.sRGBHex);
        if (hex) {
          recordRecentColor(hex);
          canvas.applyStyle(ids, { [attr]: hex });
        }
      } catch {}
    };
  }

  if (noneBtn) {
    noneBtn.onclick = ev => {
      ev.stopPropagation();
      canvas.applyStyle(ids, { [attr]: 'none' });
    };
  }
}

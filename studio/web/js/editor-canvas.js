// Visual SVG canvas engine: dual-layer rendering, hit-testing, rubber-band multi-select,
// drag-move with smart alignment guides, 8-handle resize, inline multiline text editing,
// and exact client-side SVG mutation mirroring studio/services/visual_editor.py.

const SVG_NS = 'http://www.w3.org/2000/svg';
const XLINK_NS = 'http://www.w3.org/1999/xlink';
const NON_VISUAL_TAGS = new Set([
  'defs', 'metadata', 'title', 'desc', 'style',
  'clippath', 'mask', 'lineargradient', 'radialgradient',
  'pattern', 'filter', 'marker', 'symbol',
]);
const TEXT_STYLE_INHERIT_ATTRS = new Set([
  'fill', 'font-size', 'font-weight', 'font-style', 'font-family', 'text-anchor', 'text-decoration',
]);
const SNAP_THRESHOLD = 5;
const MIN_BOX_SIZE = 8;

const measureCanvas = typeof document !== 'undefined' ? document.createElement('canvas') : null;
const measureCtx = measureCanvas ? measureCanvas.getContext('2d') : null;

function localTag(el) {
  return (el?.localName || el?.tagName || '').toLowerCase();
}

function fmtNum(v) {
  const r = Math.round(Number(v) * 1000) / 1000;
  if (!Number.isFinite(r) || Math.abs(r) < 1e-6) return '0';
  return String(r);
}

function parseNum(raw, fallback = 0) {
  if (raw == null || raw === '') return fallback;
  const n = parseFloat(String(raw).replace(/px$/i, '').trim());
  return Number.isFinite(n) ? n : fallback;
}

function normalizeColorHex(raw) {
  if (!raw) return '';
  const s = String(raw).trim();
  if (/^#[0-9a-f]{6}$/i.test(s)) return s.toUpperCase();
  if (/^#[0-9a-f]{3}$/i.test(s)) {
    return ('#' + s[1] + s[1] + s[2] + s[2] + s[3] + s[3]).toUpperCase();
  }
  const rgb = s.match(/^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i);
  if (rgb) {
    return '#' + [rgb[1], rgb[2], rgb[3]].map(v => Number(v).toString(16).padStart(2, '0')).join('').toUpperCase();
  }
  return s.toLowerCase();
}

function parseTransform(raw) {
  let m = new DOMMatrix();
  if (!raw || !raw.trim()) return m;
  const re = /([a-zA-Z]+)\s*\(([^)]*)\)/g;
  let match;
  while ((match = re.exec(raw)) !== null) {
    const cmd = match[1].toLowerCase();
    const nums = match[2].trim().split(/[\s,]+/).filter(Boolean).map(Number);
    if (cmd === 'translate' && nums.length >= 1) {
      m = m.multiply(new DOMMatrix().translate(nums[0], nums[1] || 0));
    } else if (cmd === 'scale' && nums.length >= 1) {
      m = m.multiply(new DOMMatrix().scale(nums[0], nums.length >= 2 ? nums[1] : nums[0]));
    } else if (cmd === 'rotate' && nums.length >= 1) {
      const ang = nums[0];
      if (nums.length >= 3) {
        m = m.multiply(new DOMMatrix().translate(nums[1], nums[2]).rotate(ang).translate(-nums[1], -nums[2]));
      } else {
        m = m.multiply(new DOMMatrix().rotate(ang));
      }
    } else if (cmd === 'matrix' && nums.length === 6) {
      m = m.multiply(new DOMMatrix(nums));
    }
  }
  return m;
}

function formatTransform(m) {
  const eps = 1e-5;
  const hasTrans = Math.abs(m.e) >= eps || Math.abs(m.f) >= eps;
  if (Math.abs(m.b) < eps && Math.abs(m.c) < eps) {
    if (Math.abs(m.a - 1) < eps && Math.abs(m.d - 1) < eps) {
      return hasTrans ? `translate(${fmtNum(m.e)} ${fmtNum(m.f)})` : null;
    }
    const parts = [];
    if (hasTrans) parts.push(`translate(${fmtNum(m.e)} ${fmtNum(m.f)})`);
    parts.push(Math.abs(m.a - m.d) < eps ? `scale(${fmtNum(m.a)})` : `scale(${fmtNum(m.a)} ${fmtNum(m.d)})`);
    return parts.join(' ');
  }
  if (Math.abs(m.a - m.d) < eps && Math.abs(m.b + m.c) < eps) {
    const scale = Math.hypot(m.a, m.b);
    if (scale > eps) {
      const deg = (Math.atan2(m.b, m.a) * 180) / Math.PI;
      const parts = [];
      if (hasTrans) parts.push(`translate(${fmtNum(m.e)} ${fmtNum(m.f)})`);
      if (Math.abs(deg) >= 1e-3) parts.push(`rotate(${fmtNum(deg)})`);
      if (Math.abs(scale - 1) >= eps) parts.push(`scale(${fmtNum(scale)})`);
      if (parts.length) return parts.join(' ');
    }
  }
  return `matrix(${fmtNum(m.a)} ${fmtNum(m.b)} ${fmtNum(m.c)} ${fmtNum(m.d)} ${fmtNum(m.e)} ${fmtNum(m.f)})`;
}

function safeInverse(mat) {
  if (!mat) return null;
  const det = mat.a * mat.d - mat.b * mat.c;
  if (!Number.isFinite(det) || Math.abs(det) < 1e-8) return null;
  try {
    const inv = mat.inverse();
    if (![inv.a, inv.b, inv.c, inv.d, inv.e, inv.f].every(Number.isFinite)) return null;
    return inv;
  } catch {
    return null;
  }
}

function hasAncestorTransform(el, svg) {
  let cur = el?.parentElement;
  while (cur && cur !== svg) {
    if (cur.getAttribute?.('transform')) return true;
    cur = cur.parentElement;
  }
  return false;
}

function stripInlineStyle(el, keys) {
  const raw = el.getAttribute('style');
  if (!raw) return;
  const set = new Set([...keys].map(k => k.toLowerCase()));
  const kept = raw.split(';').map(p => p.trim()).filter(Boolean).filter(part => {
    const idx = part.indexOf(':');
    if (idx < 0) return false;
    return !set.has(part.slice(0, idx).trim().toLowerCase());
  });
  if (kept.length) el.setAttribute('style', kept.join('; '));
  else el.removeAttribute('style');
}

function exclusiveClipShape(svg, el) {
  const clip = (el.getAttribute('clip-path') || '').trim();
  const m = clip.match(/^url\(\s*['"]?#([^)'"\s]+)['"]?\s*\)$/);
  if (!m) return null;
  const clipId = m[1];
  const refs = [...svg.querySelectorAll('[clip-path]')].filter(n => (n.getAttribute('clip-path') || '').trim() === clip);
  if (refs.length !== 1) return null;
  const cp = svg.querySelector(`clipPath[id="${CSS.escape(clipId)}"]`);
  if (!cp) return null;
  if ((cp.getAttribute('clipPathUnits') || '').trim() === 'objectBoundingBox') return null;
  const shapes = [...cp.children].filter(ch => ['rect', 'circle', 'ellipse'].includes(localTag(ch)));
  return shapes.length === 1 ? shapes[0] : null;
}

function shiftBasicShapeDom(el, dx, dy) {
  const tag = localTag(el);
  if (el.getAttribute('transform')) return false;
  if (tag === 'rect' || tag === 'image' || tag === 'use') {
    el.setAttribute('x', fmtNum(parseNum(el.getAttribute('x'), 0) + dx));
    el.setAttribute('y', fmtNum(parseNum(el.getAttribute('y'), 0) + dy));
    return true;
  }
  if (tag === 'circle' || tag === 'ellipse') {
    el.setAttribute('cx', fmtNum(parseNum(el.getAttribute('cx'), 0) + dx));
    el.setAttribute('cy', fmtNum(parseNum(el.getAttribute('cy'), 0) + dy));
    return true;
  }
  if (tag === 'line') {
    for (const k of ['x1', 'x2']) el.setAttribute(k, fmtNum(parseNum(el.getAttribute(k), 0) + dx));
    for (const k of ['y1', 'y2']) el.setAttribute(k, fmtNum(parseNum(el.getAttribute(k), 0) + dy));
    return true;
  }
  if (tag === 'text') {
    const tspans = [...el.children].filter(ch => localTag(ch) === 'tspan');
    if (el.hasAttribute('x') || !tspans.some(t => t.hasAttribute('x'))) {
      el.setAttribute('x', fmtNum(parseNum(el.getAttribute('x'), 0) + dx));
    }
    if (el.hasAttribute('y') || !tspans.some(t => t.hasAttribute('y'))) {
      el.setAttribute('y', fmtNum(parseNum(el.getAttribute('y'), 0) + dy));
    }
    for (const t of tspans) {
      if (t.hasAttribute('x')) t.setAttribute('x', fmtNum(parseNum(t.getAttribute('x'), 0) + dx));
      if (t.hasAttribute('y')) t.setAttribute('y', fmtNum(parseNum(t.getAttribute('y'), 0) + dy));
    }
    return true;
  }
  return false;
}

function applyMatrixDom(el, leftMat) {
  const cur = parseTransform(el.getAttribute('transform'));
  const combined = leftMat.multiply(cur);
  const formatted = formatTransform(combined);
  if (formatted) el.setAttribute('transform', formatted);
  else el.removeAttribute('transform');
}

function getElementTextValue(el) {
  if (!el) return '';
  if (localTag(el) === 'tspan') return el.textContent || '';
  const tspans = [...el.children].filter(ch => localTag(ch) === 'tspan');
  if (tspans.length) return tspans.map(t => t.textContent || '').join('\n');
  return el.textContent || '';
}

function wrapTextClient(text, { fontSize, fontFamily, fontWeight, maxWidth }) {
  const paragraphs = String(text).replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n');
  if (!maxWidth || maxWidth <= 20) return paragraphs.length ? paragraphs : [''];
  if (measureCtx) {
    measureCtx.font = `${fontWeight || 'normal'} ${fontSize}px ${fontFamily || 'PingFang SC, sans-serif'}`;
  }
  const measure = str => {
    if (measureCtx) return measureCtx.measureText(str).width;
    let w = 0;
    for (const ch of str) w += fontSize * (ch.charCodeAt(0) > 127 ? 1 : 0.56);
    return w;
  };
  const out = [];
  for (const para of paragraphs) {
    if (!para.trim()) { out.push(''); continue; }
    let line = '';
    for (const ch of para) {
      const cand = line + ch;
      if (line && measure(cand) > maxWidth) {
        out.push(line);
        line = ch;
      } else {
        line = cand;
      }
    }
    if (line) out.push(line);
  }
  return out.length ? out : [''];
}

function extractLineStep(textEl, fontSize, explicitRatio = null) {
  if (explicitRatio) return Math.max(fontSize * 0.9, fontSize * explicitRatio);
  const tspans = [...textEl.children].filter(ch => localTag(ch) === 'tspan');
  if (tspans.length >= 2) {
    const dy = parseNum(tspans[1].getAttribute('dy'), 0);
    if (dy > 1) return dy;
    if (tspans[0].hasAttribute('y') && tspans[1].hasAttribute('y')) {
      const diff = parseNum(tspans[1].getAttribute('y')) - parseNum(tspans[0].getAttribute('y'));
      if (diff > 1) return diff;
    }
  }
  return Math.round(fontSize * 1.35 * 100) / 100;
}

function elementTypeLabel(el) {
  if (!el) return '';
  const prot = el.getAttribute('data-studio-protected');
  if (prot === 'chart') return '原生图表（受保护）';
  if (prot === 'table') return '原生表格（受保护）';
  if (prot) return '原生对象（受保护）';
  if (el.getAttribute('data-studio-icon') === 'true') return '矢量图标';
  const tag = localTag(el);
  if (tag === 'text' || tag === 'tspan') return '文本框';
  if (tag === 'image') return '图片';
  if (tag === 'rect') return '矩形卡片';
  if (tag === 'circle' || tag === 'ellipse') return '圆形 / 椭圆';
  if (tag === 'line') return '线条';
  if (tag === 'path' || tag === 'polygon' || tag === 'polyline') return '矢量图形';
  if (tag === 'g') return '元素组';
  return tag;
}

function findImageInside(el) {
  if (!el) return null;
  if (localTag(el) === 'image') return el;
  if (localTag(el) === 'g') {
    const imgs = el.querySelectorAll('image');
    if (imgs.length === 1) return imgs[0];
  }
  return null;
}

function parentGroupOf(el, svg) {
  let cur = el?.parentElement;
  while (cur && cur !== svg) {
    if (localTag(cur) === 'g' && cur.hasAttribute('data-edit-id') && cur.getAttribute('data-studio-locked') !== 'true') {
      return cur;
    }
    cur = cur.parentElement;
  }
  return null;
}

const MIN_ZOOM = 0.25;
const MAX_ZOOM = 3.0;
const ZOOM_STEPS = [0.25, 0.33, 0.5, 0.67, 0.75, 0.9, 1.0, 1.15, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0];

class EditorCanvas {
  constructor({ viewport, stageWrap, svgHost, overlay, contextMenu, store, onRequestReplaceImage, onStatus, onScaleChange }) {
    this.viewport = viewport;
    this.stageWrap = stageWrap;
    this.svgHost = svgHost;
    this.overlay = overlay;
    this.contextMenu = contextMenu;
    this.store = store;
    this.onRequestReplaceImage = onRequestReplaceImage;
    this.onStatus = onStatus || (() => {});
    this.onScaleChange = onScaleChange || (() => {});

    this.svg = null;
    this.canvasBox = { x: 0, y: 0, width: 1280, height: 720 };
    this.scale = 1;
    this.hoverId = null;
    this.interaction = null;
    this.inlineEditor = null;
    this.activeGuides = [];
    this.spacePressed = false;
    this._stylePreview = null;

    this._bindEvents();
    this.resizeObserver = new ResizeObserver(() => this.updateScale());
    this.resizeObserver.observe(this.viewport);
  }

  destroy() {
    this.closeInlineEditor(false);
    this.closeContextMenu();
    this.resizeObserver.disconnect();
  }

  serializeSvg() {
    if (!this.svg) return '';
    return new XMLSerializer().serializeToString(this.svg);
  }

  getElement(id) {
    if (!this.svg || !id) return null;
    return this.svg.querySelector(`[data-edit-id="${CSS.escape(id)}"]`);
  }

  getSelectedElements() {
    return [...this.store.selectedIds].map(id => this.getElement(id)).filter(Boolean);
  }

  extractSlideColors(limit = 9) {
    if (!this.svg) return [];
    const counts = new Map();
    const record = raw => {
      if (!raw) return;
      const s = String(raw).trim();
      if (!s || s === 'none' || s === 'transparent' || s.startsWith('url(')) return;
      const hex = normalizeColorHex(s);
      if (/^#[0-9A-F]{6}$/.test(hex)) {
        counts.set(hex, (counts.get(hex) || 0) + 1);
      }
    };
    const nodes = this.svg.querySelectorAll('text, tspan, rect, circle, ellipse, path, polygon, line, polyline, stop');
    for (const node of nodes) {
      record(node.getAttribute('fill'));
      record(node.getAttribute('stroke'));
      record(node.getAttribute('stop-color'));
      const style = node.getAttribute('style');
      if (style) {
        const mFill = style.match(/(?:^|;)\s*fill\s*:\s*([^;]+)/i);
        if (mFill) record(mFill[1]);
        const mStroke = style.match(/(?:^|;)\s*stroke\s*:\s*([^;]+)/i);
        if (mStroke) record(mStroke[1]);
      }
    }
    return [...counts.entries()]
      .sort((a, b) => b[1] - a[1])
      .map(([hex]) => hex)
      .slice(0, limit);
  }

  renderActivePage() {
    this.clearStylePreview();
    this.closeInlineEditor(false);
    this.closeContextMenu();
    this.hoverId = null;
    const page = this.store.activePage();
    if (!page) {
      this.svgHost.replaceChildren();
      this.svg = null;
      this.renderOverlay();
      return;
    }
    const parser = new DOMParser();
    const doc = parser.parseFromString(page.svg, 'image/svg+xml');
    const parsedSvg = doc.documentElement;
    if (!parsedSvg || parsedSvg.tagName.toLowerCase() === 'parsererror' || doc.querySelector('parsererror')) {
      this.svgHost.replaceChildren();
      this.svg = null;
      this.onStatus('此页 SVG 无法解析。');
      return;
    }
    this.canvasBox = { ...page.canvas };
    parsedSvg.setAttribute('width', String(this.canvasBox.width));
    parsedSvg.setAttribute('height', String(this.canvasBox.height));
    parsedSvg.style.display = 'block';
    parsedSvg.style.width = '100%';
    parsedSvg.style.height = '100%';
    this.svgHost.replaceChildren(document.importNode(parsedSvg, true));
    this.svg = this.svgHost.querySelector('svg');
    this.updateScale();
    this.renderOverlay();
  }

  updateScale() {
    if (!this.svg) return;
    const vw = Math.max(240, this.viewport.clientWidth - 72);
    const vh = Math.max(180, this.viewport.clientHeight - 108);
    const { width, height } = this.canvasBox;
    let nextScale;
    if (this.store.zoom === 'fit') {
      nextScale = Math.min(vw / width, vh / height, 1.5);
    } else {
      nextScale = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Number(this.store.zoom) || 1));
    }
    this.scale = nextScale;
    const pxW = Math.round(width * nextScale);
    const pxH = Math.round(height * nextScale);
    this.stageWrap.style.width = pxW + 'px';
    this.stageWrap.style.height = pxH + 'px';
    this.renderOverlay();
    if (this.inlineEditor) this.positionInlineEditor();
    this.onScaleChange(this.scale, this.store.zoom);
  }

  setZoomAnchored(nextValue, clientX = null, clientY = null) {
    if (!this.svg) return;
    if (nextValue === 'fit') {
      this.store.setZoom('fit');
      this.viewport.scrollLeft = 0;
      this.viewport.scrollTop = 0;
      return;
    }
    const clamped = Math.round(Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Number(nextValue) || 1)) * 1000) / 1000;
    const vRect = this.viewport.getBoundingClientRect();
    const ax = clientX ?? (vRect.left + vRect.width / 2);
    const ay = clientY ?? (vRect.top + vRect.height / 2);
    const before = this.stageWrap.getBoundingClientRect();
    const prevScale = this.scale || 1;
    const relX = (ax - before.left) / prevScale;
    const relY = (ay - before.top) / prevScale;

    this.store.setZoom(clamped);

    const after = this.stageWrap.getBoundingClientRect();
    const targetX = after.left + relX * this.scale;
    const targetY = after.top + relY * this.scale;
    this.viewport.scrollLeft += targetX - ax;
    this.viewport.scrollTop += targetY - ay;
  }

  stepZoom(direction, clientX = null, clientY = null) {
    if (!this.svg) return;
    const cur = this.scale || 1;
    let target;
    if (direction > 0) {
      target = ZOOM_STEPS.find(s => s > cur + 0.015) ?? MAX_ZOOM;
    } else {
      target = [...ZOOM_STEPS].reverse().find(s => s < cur - 0.015) ?? MIN_ZOOM;
    }
    this.setZoomAnchored(target, clientX, clientY);
  }

  setSpacePan(active) {
    const next = Boolean(active);
    if (this.spacePressed === next) return;
    this.spacePressed = next;
    this.viewport.classList.toggle('is-pan-ready', next);
    if (next && this.hoverId && !this.interaction) {
      this.hoverId = null;
      this.renderOverlay();
    }
  }

  _onWheel(e) {
    if (!this.svg) return;
    if (!(e.ctrlKey || e.metaKey)) return;
    e.preventDefault();
    const dy = Math.max(-80, Math.min(80, e.deltaY));
    const factor = Math.exp(-dy * 0.0085);
    const next = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, this.scale * factor));
    if (Math.abs(next - this.scale) < 0.002) return;
    this.setZoomAnchored(next, e.clientX, e.clientY);
  }

  _startPan(downEvent) {
    downEvent.preventDefault();
    downEvent.stopPropagation();
    const startX = downEvent.clientX;
    const startY = downEvent.clientY;
    const startLeft = this.viewport.scrollLeft;
    const startTop = this.viewport.scrollTop;
    this.interaction = { type: 'pan' };
    this.viewport.classList.add('is-panning');

    const onMove = ev => {
      this.viewport.scrollLeft = startLeft - (ev.clientX - startX);
      this.viewport.scrollTop = startTop - (ev.clientY - startY);
    };
    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
      this.viewport.classList.remove('is-panning');
      this.interaction = null;
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
  }

  screenToRoot(clientX, clientY) {
    if (!this.svg) return { x: 0, y: 0 };
    const inv = safeInverse(this.svg.getScreenCTM());
    if (!inv) return { x: 0, y: 0 };
    const pt = new DOMPoint(clientX, clientY).matrixTransform(inv);
    return { x: Number.isFinite(pt.x) ? pt.x : 0, y: Number.isFinite(pt.y) ? pt.y : 0 };
  }

  rootDeltaToParentLocal(el, dRootX, dRootY) {
    const parent = el.parentElement;
    if (!parent || parent === this.svg) return { dx: dRootX, dy: dRootY };
    const rootInv = safeInverse(this.svg.getScreenCTM());
    const parentCtm = parent.getScreenCTM?.();
    if (!rootInv || !parentCtm) return { dx: dRootX, dy: dRootY };
    const rel = rootInv.multiply(parentCtm);
    const det = rel.a * rel.d - rel.b * rel.c;
    if (!Number.isFinite(det) || Math.abs(det) < 1e-8) return { dx: dRootX, dy: dRootY };
    return {
      dx: (rel.d * dRootX - rel.c * dRootY) / det,
      dy: (-rel.b * dRootX + rel.a * dRootY) / det,
    };
  }

  rootPointToParentLocal(el, rx, ry) {
    const parent = el.parentElement;
    if (!parent || parent === this.svg) return { x: rx, y: ry };
    const rootInv = safeInverse(this.svg.getScreenCTM());
    const parentCtm = parent.getScreenCTM?.();
    if (!rootInv || !parentCtm) return { x: rx, y: ry };
    const inv = safeInverse(rootInv.multiply(parentCtm));
    if (!inv) return { x: rx, y: ry };
    const pt = new DOMPoint(rx, ry).matrixTransform(inv);
    return { x: Number.isFinite(pt.x) ? pt.x : rx, y: Number.isFinite(pt.y) ? pt.y : ry };
  }

  getRootBBox(el) {
    if (!this.svg || !el) return null;
    const rect = el.getBoundingClientRect();
    if (!rect || (rect.width === 0 && rect.height === 0)) return null;
    const inv = safeInverse(this.svg.getScreenCTM());
    if (!inv) return null;
    const tl = new DOMPoint(rect.left, rect.top).matrixTransform(inv);
    const br = new DOMPoint(rect.right, rect.bottom).matrixTransform(inv);
    if (![tl.x, tl.y, br.x, br.y].every(Number.isFinite)) return null;
    return {
      x: Math.min(tl.x, br.x),
      y: Math.min(tl.y, br.y),
      width: Math.abs(br.x - tl.x),
      height: Math.abs(br.y - tl.y),
    };
  }

  getSelectionBBox(elements = this.getSelectedElements()) {
    const boxes = elements.map(el => this.getRootBBox(el)).filter(Boolean);
    if (!boxes.length) return null;
    const minX = Math.min(...boxes.map(b => b.x));
    const minY = Math.min(...boxes.map(b => b.y));
    const maxX = Math.max(...boxes.map(b => b.x + b.width));
    const maxY = Math.max(...boxes.map(b => b.y + b.height));
    return { x: minX, y: minY, width: maxX - minX, height: maxY - minY };
  }

  rootToOverlayPx(box) {
    return {
      left: (box.x - this.canvasBox.x) * this.scale,
      top: (box.y - this.canvasBox.y) * this.scale,
      width: Math.max(2, box.width * this.scale),
      height: Math.max(2, box.height * this.scale),
    };
  }

  resolvePickTarget(rawEl, { allowBackground = false } = {}) {
    if (!rawEl || !this.svg || !this.svg.contains(rawEl)) return null;
    let cur = rawEl;
    while (cur && cur !== this.svg) {
      if (cur.getAttribute?.('data-studio-locked') === 'true') return { locked: true, el: cur };
      cur = cur.parentElement;
    }
    // Bubble up into protected native groups or icon groups
    cur = rawEl;
    let protectedRoot = null;
    let iconRoot = null;
    while (cur && cur !== this.svg) {
      if (cur.hasAttribute?.('data-studio-protected')) protectedRoot = cur;
      if (cur.getAttribute?.('data-studio-icon') === 'true') iconRoot = cur;
      cur = cur.parentElement;
    }
    if (protectedRoot && protectedRoot.hasAttribute('data-edit-id')) return { el: protectedRoot };
    if (iconRoot && iconRoot.hasAttribute('data-edit-id')) return { el: iconRoot };

    cur = rawEl;
    while (cur && cur !== this.svg) {
      if (cur.hasAttribute?.('data-edit-id')) {
        if (localTag(cur) === 'tspan' && cur.parentElement && localTag(cur.parentElement) === 'text' && cur.parentElement.hasAttribute('data-edit-id')) {
          return { el: cur.parentElement };
        }
        if (!allowBackground && (cur.getAttribute('data-pptx-role') || '').toLowerCase() === 'background') {
          return null;
        }
        // Treat full-canvas untagged background rect as background so rubber-band works cleanly
        if (!allowBackground && localTag(cur) === 'rect' && cur.parentElement === this.svg) {
          const b = this.getRootBBox(cur);
          if (b && b.width >= this.canvasBox.width * 0.96 && b.height >= this.canvasBox.height * 0.96) {
            return null;
          }
        }
        return { el: cur };
      }
      cur = cur.parentElement;
    }
    return null;
  }

  hitTestAt(clientX, clientY, { allowBackground = false } = {}) {
    if (!this.svg) return null;
    const hits = document.elementsFromPoint(clientX, clientY);
    for (const node of hits) {
      if (!this.svg.contains(node) || node === this.svg) continue;
      const res = this.resolvePickTarget(node, { allowBackground });
      if (res) return res;
    }
    return null;
  }

  collectAllHitsAt(clientX, clientY) {
    if (!this.svg) return [];
    const seen = new Set();
    const list = [];
    for (const node of document.elementsFromPoint(clientX, clientY)) {
      if (!this.svg.contains(node) || node === this.svg) continue;
      const res = this.resolvePickTarget(node, { allowBackground: true });
      if (!res || res.locked || !res.el) continue;
      const id = res.el.getAttribute('data-edit-id');
      if (id && !seen.has(id)) {
        seen.add(id);
        list.push(res.el);
      }
    }
    return list;
  }

  // ---- Event Wiring ------------------------------------------------------

  _bindEvents() {
    this.viewport.addEventListener('wheel', e => this._onWheel(e), { passive: false });
    this.viewport.addEventListener('pointerdown', e => {
      if (this.inlineEditor && this.inlineEditor.textarea.contains(e.target)) return;
      if (e.button === 1 || (e.button === 0 && this.spacePressed)) {
        this._startPan(e);
      }
    }, true);
    this.stageWrap.addEventListener('pointermove', e => this._onPointerMove(e));
    this.stageWrap.addEventListener('pointerleave', () => {
      if (!this.interaction && this.hoverId) {
        this.hoverId = null;
        this.renderOverlay();
      }
    });
    this.stageWrap.addEventListener('pointerdown', e => this._onPointerDown(e));
    this.stageWrap.addEventListener('dblclick', e => this._onDoubleClick(e));
    this.stageWrap.addEventListener('contextmenu', e => this._onContextMenu(e));
    this.viewport.addEventListener('pointerdown', e => {
      if (this.spacePressed || e.button !== 0) return;
      if (e.target === this.viewport && !this.inlineEditor) {
        this.closeContextMenu();
        this.store.setSelection([]);
      }
    });
    document.addEventListener('pointerdown', e => {
      if (!this.contextMenu.hidden && !this.contextMenu.contains(e.target)) {
        this.closeContextMenu();
      }
    });
  }

  _onPointerMove(e) {
    if (this.interaction || this.inlineEditor || this.store.busy || this.spacePressed) return;
    if (e.target.closest?.('.sse-handle')) return;
    const hit = this.hitTestAt(e.clientX, e.clientY);
    const nextHover = hit && !hit.locked ? hit.el.getAttribute('data-edit-id') : null;
    if (nextHover !== this.hoverId) {
      this.hoverId = nextHover;
      this.renderOverlay();
    }
  }

  _onPointerDown(e) {
    if (e.button !== 0 || this.store.busy) return;
    this.closeContextMenu();
    if (this.inlineEditor) {
      if (this.inlineEditor.textarea.contains(e.target)) return;
      this.closeInlineEditor(true);
    }

    const handle = e.target.closest?.('.sse-handle');
    if (handle) {
      e.preventDefault();
      this._startResize(e, handle.dataset.handle);
      return;
    }

    const hit = this.hitTestAt(e.clientX, e.clientY);
    if (hit?.locked) {
      this.onStatus('母版或原稿锁定对象不可直接移动，请点选当前页内容元素。');
      return;
    }

    if (!hit) {
      e.preventDefault();
      if (!e.shiftKey) this.store.setSelection([]);
      this._startRubberBand(e);
      return;
    }

    e.preventDefault();
    const id = hit.el.getAttribute('data-edit-id');
    if (e.shiftKey) {
      const next = new Set(this.store.selectedIds);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      this.store.setSelection(next);
      return;
    }

    // If clicking an element inside an already-selected group, keep dragging the group
    const selectedEls = this.getSelectedElements();
    const keepGroup = selectedEls.some(sel => sel === hit.el || sel.contains(hit.el));
    if (!keepGroup) {
      this.store.setSelection([id]);
    }
    this._startDrag(e);
  }

  _onDoubleClick(e) {
    if (this.store.busy) return;
    const hit = this.hitTestAt(e.clientX, e.clientY);
    if (!hit || hit.locked || !hit.el) return;
    const el = hit.el;
    if (el.hasAttribute('data-studio-protected')) {
      this.onStatus('原生图表/表格已整体保护，可拖移或缩放；修改数据请下载 PPTX 或使用单页 AI 重做。');
      return;
    }
    if (localTag(el) === 'text') {
      this.store.setSelection([el.getAttribute('data-edit-id')]);
      this.openInlineTextEditor(el);
      return;
    }
    const img = findImageInside(el);
    if (img) {
      this.store.setSelection([img.getAttribute('data-edit-id') || el.getAttribute('data-edit-id')]);
      this.onRequestReplaceImage?.(img.getAttribute('data-edit-id') || el.getAttribute('data-edit-id'));
    }
  }

  _onContextMenu(e) {
    if (!this.svg || this.store.busy) return;
    e.preventDefault();
    const hits = this.collectAllHitsAt(e.clientX, e.clientY);
    const topHit = hits[0] || null;
    if (topHit && !this.store.selectedIds.has(topHit.getAttribute('data-edit-id'))) {
      this.store.setSelection([topHit.getAttribute('data-edit-id')]);
    }
    this._showContextMenu(e.clientX, e.clientY, hits);
  }

  // ---- Drag Move + Smart Guides ------------------------------------------

  _collectSnapTargets(excludedSet) {
    const xs = [this.canvasBox.x, this.canvasBox.x + this.canvasBox.width / 2, this.canvasBox.x + this.canvasBox.width];
    const ys = [this.canvasBox.y, this.canvasBox.y + this.canvasBox.height / 2, this.canvasBox.y + this.canvasBox.height];
    if (!this.svg) return { xs, ys };
    const candidates = [...this.svg.children].filter(ch => !NON_VISUAL_TAGS.has(localTag(ch)) && ch.hasAttribute('data-edit-id'));
    for (const el of candidates) {
      const id = el.getAttribute('data-edit-id');
      if (excludedSet.has(id)) continue;
      if ((el.getAttribute('data-pptx-role') || '').toLowerCase() === 'background') continue;
      if ([...excludedSet].some(selId => el.contains(this.getElement(selId)))) continue;
      const b = this.getRootBBox(el);
      if (!b || b.width >= this.canvasBox.width * 0.95) continue;
      xs.push(b.x, b.x + b.width / 2, b.x + b.width);
      ys.push(b.y, b.y + b.height / 2, b.y + b.height);
    }
    return { xs, ys };
  }

  _computeSnap(box, targets) {
    let snapDx = 0;
    let snapDy = 0;
    const guides = [];
    if (!this.store.snapEnabled) return { snapDx, snapDy, guides };

    const bx = [box.x, box.x + box.width / 2, box.x + box.width];
    let bestX = SNAP_THRESHOLD + 0.01;
    let matchX = null;
    for (const p of bx) {
      for (const tx of targets.xs) {
        const diff = tx - p;
        if (Math.abs(diff) < bestX) {
          bestX = Math.abs(diff);
          snapDx = diff;
          matchX = tx;
        }
      }
    }
    if (matchX !== null) guides.push({ axis: 'x', pos: matchX });

    const by = [box.y, box.y + box.height / 2, box.y + box.height];
    let bestY = SNAP_THRESHOLD + 0.01;
    let matchY = null;
    for (const p of by) {
      for (const ty of targets.ys) {
        const diff = ty - p;
        if (Math.abs(diff) < bestY) {
          bestY = Math.abs(diff);
          snapDy = diff;
          matchY = ty;
        }
      }
    }
    if (matchY !== null) guides.push({ axis: 'y', pos: matchY });
    return { snapDx, snapDy, guides };
  }

  _startDrag(downEvent) {
    const selected = this.getSelectedElements();
    if (!selected.length) return;
    // Drop elements whose ancestor is also selected to avoid double movement
    const topSelected = selected.filter(el => !selected.some(other => other !== el && other.contains(el)));
    const startRoot = this.screenToRoot(downEvent.clientX, downEvent.clientY);
    const startBBox = this.getSelectionBBox(topSelected);
    if (!startBBox) return;
    const snapTargets = this._collectSnapTargets(new Set(topSelected.map(el => el.getAttribute('data-edit-id'))));

    const snapshots = topSelected.map(el => ({
      el,
      id: el.getAttribute('data-edit-id'),
      origTransform: el.getAttribute('transform'),
    }));

    this.interaction = {
      type: 'drag',
      moved: false,
      lastRootDx: 0,
      lastRootDy: 0,
    };

    const onMove = ev => {
      const cur = this.screenToRoot(ev.clientX, ev.clientY);
      let rdx = cur.x - startRoot.x;
      let rdy = cur.y - startRoot.y;
      if (!this.interaction.moved && Math.hypot(rdx, rdy) * this.scale < 3) return;
      this.interaction.moved = true;
      if (ev.shiftKey) {
        if (Math.abs(rdx) > Math.abs(rdy)) rdy = 0;
        else rdx = 0;
      }
      const previewBox = { x: startBBox.x + rdx, y: startBBox.y + rdy, width: startBBox.width, height: startBBox.height };
      const { snapDx, snapDy, guides } = this._computeSnap(previewBox, snapTargets);
      rdx += snapDx;
      rdy += snapDy;
      this.activeGuides = guides;
      this.interaction.lastRootDx = rdx;
      this.interaction.lastRootDy = rdy;

      for (const item of snapshots) {
        const { dx, dy } = this.rootDeltaToParentLocal(item.el, rdx, rdy);
        if (item.origTransform) item.el.setAttribute('transform', item.origTransform);
        else item.el.removeAttribute('transform');
        applyMatrixDom(item.el, new DOMMatrix().translate(dx, dy));
      }
      this.renderOverlay();
    };

    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
      window.removeEventListener('blur', onUp);
      const { moved, lastRootDx, lastRootDy } = this.interaction || {};
      this.interaction = null;
      this.activeGuides = [];

      // Restore temporary preview transform first
      for (const item of snapshots) {
        if (item.origTransform) item.el.setAttribute('transform', item.origTransform);
        else item.el.removeAttribute('transform');
      }

      if (moved && (Math.abs(lastRootDx) > 0.25 || Math.abs(lastRootDy) > 0.25)) {
        const ops = [];
        for (const item of snapshots) {
          const { dx, dy } = this.rootDeltaToParentLocal(item.el, lastRootDx, lastRootDy);
          const rdx = Math.round(dx * 100) / 100;
          const rdy = Math.round(dy * 100) / 100;
          const clip = localTag(item.el) === 'image' ? exclusiveClipShape(this.svg, item.el) : null;
          if (shiftBasicShapeDom(item.el, rdx, rdy)) {
            if (clip) shiftBasicShapeDom(clip, rdx, rdy);
          } else {
            applyMatrixDom(item.el, new DOMMatrix().translate(rdx, rdy));
          }
          ops.push({ type: 'move', target: item.id, dx: rdx, dy: rdy });
        }
        this.store.recordSlideMutation(ops, this.serializeSvg(), { label: 'move' });
      }
      this.renderOverlay();
    };

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
    window.addEventListener('blur', onUp);
  }

  // ---- 8-Handle Resize ---------------------------------------------------

  _startResize(downEvent, handleDir) {
    const selected = this.getSelectedElements();
    if (selected.length !== 1) return;
    const el = selected[0];
    const id = el.getAttribute('data-edit-id');
    const tag = localTag(el);
    const startBox = this.getRootBBox(el);
    if (!startBox || startBox.width < 1 || startBox.height < 1) return;
    const startRoot = this.screenToRoot(downEvent.clientX, downEvent.clientY);
    const origSvgHtml = this.serializeSvg();
    const origFontSize = parseNum(window.getComputedStyle(el).fontSize, 20);
    const lockAspectDefault = el.hasAttribute('data-studio-protected') || tag === 'image' || tag === 'circle';

    this.interaction = { type: 'resize', dir: handleDir, curBox: { ...startBox } };

    const computeBox = (ev) => {
      const pt = this.screenToRoot(ev.clientX, ev.clientY);
      const dx = pt.x - startRoot.x;
      const dy = pt.y - startRoot.y;
      let { x, y, width, height } = startBox;
      if (handleDir.includes('e')) width = Math.max(MIN_BOX_SIZE, startBox.width + dx);
      if (handleDir.includes('s')) height = Math.max(MIN_BOX_SIZE, startBox.height + dy);
      if (handleDir.includes('w')) {
        const nw = Math.max(MIN_BOX_SIZE, startBox.width - dx);
        x = startBox.x + (startBox.width - nw);
        width = nw;
      }
      if (handleDir.includes('n')) {
        const nh = Math.max(MIN_BOX_SIZE, startBox.height - dy);
        y = startBox.y + (startBox.height - nh);
        height = nh;
      }
      const keepAspect = ev.shiftKey || (lockAspectDefault && handleDir.length === 2);
      if (keepAspect) {
        const ratio = startBox.width / startBox.height;
        if (Math.abs(width / startBox.width - 1) >= Math.abs(height / startBox.height - 1)) {
          const nh = Math.max(MIN_BOX_SIZE, width / ratio);
          if (handleDir.includes('n')) y = startBox.y + startBox.height - nh;
          height = nh;
        } else {
          const nw = Math.max(MIN_BOX_SIZE, height * ratio);
          if (handleDir.includes('w')) x = startBox.x + startBox.width - nw;
          width = nw;
        }
      }
      return { x, y, width, height };
    };

    const origTransform = el.getAttribute('transform');
    const origGeom = {
      x: el.getAttribute('x'), y: el.getAttribute('y'),
      width: el.getAttribute('width'), height: el.getAttribute('height'),
      cx: el.getAttribute('cx'), cy: el.getAttribute('cy'),
      r: el.getAttribute('r'), rx: el.getAttribute('rx'), ry: el.getAttribute('ry'),
      fontSize: el.getAttribute('font-size'),
    };
    const clip = tag === 'image' ? exclusiveClipShape(this.svg, el) : null;
    const origClip = clip ? {
      x: clip.getAttribute('x'), y: clip.getAttribute('y'),
      width: clip.getAttribute('width'), height: clip.getAttribute('height'),
      cx: clip.getAttribute('cx'), cy: clip.getAttribute('cy'),
      r: clip.getAttribute('r'), rx: clip.getAttribute('rx'), ry: clip.getAttribute('ry'),
    } : null;
    const origTspanFonts = tag === 'text'
      ? [...el.children].filter(ch => localTag(ch) === 'tspan').map(ch => ({
          el: ch,
          fontSize: ch.getAttribute('font-size'),
          style: ch.getAttribute('style'),
        }))
      : [];

    const restorePreview = () => {
      if (origTransform) el.setAttribute('transform', origTransform);
      else el.removeAttribute('transform');
      for (const [k, v] of Object.entries(origGeom)) {
        const attr = k === 'fontSize' ? 'font-size' : k;
        if (v == null) el.removeAttribute(attr);
        else el.setAttribute(attr, v);
      }
      for (const ts of origTspanFonts) {
        if (ts.fontSize == null) ts.el.removeAttribute('font-size');
        else ts.el.setAttribute('font-size', ts.fontSize);
        if (ts.style == null) ts.el.removeAttribute('style');
        else ts.el.setAttribute('style', ts.style);
      }
      if (clip && origClip) {
        for (const [k, v] of Object.entries(origClip)) {
          if (v == null) clip.removeAttribute(k);
          else clip.setAttribute(k, v);
        }
      }
    };

    const syncClipBox = (nextBox) => {
      if (!clip) return;
      const ctag = localTag(clip);
      if (ctag === 'rect') {
        clip.setAttribute('x', fmtNum(nextBox.x));
        clip.setAttribute('y', fmtNum(nextBox.y));
        clip.setAttribute('width', fmtNum(nextBox.width));
        clip.setAttribute('height', fmtNum(nextBox.height));
      } else if (ctag === 'circle') {
        clip.setAttribute('cx', fmtNum(nextBox.x + nextBox.width / 2));
        clip.setAttribute('cy', fmtNum(nextBox.y + nextBox.height / 2));
        clip.setAttribute('r', fmtNum(Math.min(nextBox.width, nextBox.height) / 2));
      } else if (ctag === 'ellipse') {
        clip.setAttribute('cx', fmtNum(nextBox.x + nextBox.width / 2));
        clip.setAttribute('cy', fmtNum(nextBox.y + nextBox.height / 2));
        clip.setAttribute('rx', fmtNum(nextBox.width / 2));
        clip.setAttribute('ry', fmtNum(nextBox.height / 2));
      }
    };

    const applyBox = (nextBox) => {
      restorePreview();
      const canDirectBox = (tag === 'rect' || tag === 'image') && !origTransform && !hasAncestorTransform(el, this.svg);
      if (canDirectBox) {
        el.setAttribute('x', fmtNum(nextBox.x));
        el.setAttribute('y', fmtNum(nextBox.y));
        el.setAttribute('width', fmtNum(nextBox.width));
        el.setAttribute('height', fmtNum(nextBox.height));
        syncClipBox(nextBox);
        return {
          type: 'resize', target: id,
          x: Math.round(nextBox.x * 100) / 100,
          y: Math.round(nextBox.y * 100) / 100,
          width: Math.round(nextBox.width * 100) / 100,
          height: Math.round(nextBox.height * 100) / 100,
        };
      }
      if (tag === 'text') {
        const scale = Math.max(0.2, Math.min(6, nextBox.height / startBox.height));
        const nextSize = Math.max(6, Math.min(300, Math.round(origFontSize * scale * 10) / 10));
        const { dx, dy } = this.rootDeltaToParentLocal(el, nextBox.x - startBox.x, nextBox.y - startBox.y);
        stripInlineStyle(el, ['font-size']);
        el.setAttribute('font-size', fmtNum(nextSize));
        for (const ts of origTspanFonts) {
          stripInlineStyle(ts.el, ['font-size']);
          if (ts.fontSize != null) ts.el.setAttribute('font-size', fmtNum(nextSize));
        }
        if (Math.abs(dx) > 0.1 || Math.abs(dy) > 0.1) {
          if (!shiftBasicShapeDom(el, dx, dy)) applyMatrixDom(el, new DOMMatrix().translate(dx, dy));
        }
        return {
          type: 'resize', target: id, fontSize: nextSize,
          dx: Math.round(dx * 100) / 100, dy: Math.round(dy * 100) / 100,
        };
      }
      const sx = Math.max(0.05, Math.min(20, nextBox.width / startBox.width));
      const sy = Math.max(0.05, Math.min(20, nextBox.height / startBox.height));
      const anchorRootX = handleDir.includes('w') ? startBox.x + startBox.width : startBox.x;
      const anchorRootY = handleDir.includes('n') ? startBox.y + startBox.height : startBox.y;
      const anchorLocal = this.rootPointToParentLocal(el, anchorRootX, anchorRootY);
      const mat = new DOMMatrix()
        .translate(anchorLocal.x, anchorLocal.y)
        .scale(sx, sy)
        .translate(-anchorLocal.x, -anchorLocal.y);
      applyMatrixDom(el, mat);
      return {
        type: 'resize', target: id,
        sx: Math.round(sx * 10000) / 10000,
        sy: Math.round(sy * 10000) / 10000,
        ax: Math.round(anchorLocal.x * 100) / 100,
        ay: Math.round(anchorLocal.y * 100) / 100,
        dx: 0, dy: 0,
      };
    };

    let lastOp = null;
    const onMove = ev => {
      const nextBox = computeBox(ev);
      this.interaction.curBox = nextBox;
      lastOp = applyBox(nextBox);
      this.renderOverlay();
    };

    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
      window.removeEventListener('blur', onUp);
      this.interaction = null;
      if (lastOp && this.serializeSvg() !== origSvgHtml) {
        this.store.recordSlideMutation([lastOp], this.serializeSvg(), { label: 'resize' });
      }
      this.renderOverlay();
    };

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
    window.addEventListener('blur', onUp);
  }

  // ---- Rubber-Band Multi-Select ------------------------------------------

  _startRubberBand(downEvent) {
    const start = this.screenToRoot(downEvent.clientX, downEvent.clientY);
    this.interaction = { type: 'rubber', start, end: start };

    const onMove = ev => {
      this.interaction.end = this.screenToRoot(ev.clientX, ev.clientY);
      this.renderOverlay();
    };

    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
      window.removeEventListener('blur', onUp);
      const { start: s, end: e } = this.interaction || { start, end: start };
      this.interaction = null;
      const rx = Math.min(s.x, e.x);
      const ry = Math.min(s.y, e.y);
      const rw = Math.abs(e.x - s.x);
      const rh = Math.abs(e.y - s.y);
      if (rw * this.scale > 6 || rh * this.scale > 6) {
        const picked = [];
        const topNodes = [...this.svg.children].filter(ch => !NON_VISUAL_TAGS.has(localTag(ch)) && ch.hasAttribute('data-edit-id'));
        for (const el of topNodes) {
          if (el.getAttribute('data-studio-locked') === 'true') continue;
          if ((el.getAttribute('data-pptx-role') || '').toLowerCase() === 'background') continue;
          const b = this.getRootBBox(el);
          if (!b || b.width >= this.canvasBox.width * 0.95) continue;
          const intersects = !(b.x + b.width < rx || b.x > rx + rw || b.y + b.height < ry || b.y > ry + rh);
          if (intersects) picked.push(el.getAttribute('data-edit-id'));
        }
        this.store.setSelection(picked);
      }
      this.renderOverlay();
    };

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
    window.addEventListener('blur', onUp);
  }

  // ---- Inline Multiline Text Editor --------------------------------------

  openInlineTextEditor(el) {
    if (!el || localTag(el) !== 'text') return;
    this.closeInlineEditor(true);
    const id = el.getAttribute('data-edit-id');
    const box = this.getRootBBox(el);
    if (!box) return;
    const style = window.getComputedStyle(el);
    const fontSize = parseNum(style.fontSize, 20);
    const initialText = getElementTextValue(el);
    const tspans = [...el.children].filter(ch => localTag(ch) === 'tspan');
    const maxWidth = Math.max(box.width + 16, 120);

    const textarea = document.createElement('textarea');
    textarea.className = 'sse-inline-textarea';
    textarea.value = initialText;
    textarea.maxLength = 4000;
    textarea.spellcheck = false;
    textarea.setAttribute('aria-label', '原位编辑文字');
    textarea.style.fontFamily = style.fontFamily;
    textarea.style.fontWeight = style.fontWeight;
    textarea.style.fontStyle = style.fontStyle;
    textarea.style.color = normalizeColorHex(style.fill) || '#14131a';
    const anchor = el.getAttribute('text-anchor') || style.textAnchor || 'start';
    textarea.style.textAlign = anchor === 'middle' ? 'center' : anchor === 'end' ? 'right' : 'left';

    this.overlay.append(textarea);
    el.style.visibility = 'hidden';

    this.inlineEditor = {
      el, id, textarea, initialText,
      wrap: tspans.length > 1,
      maxWidth,
      fontSize,
    };
    this.positionInlineEditor();
    textarea.focus();
    textarea.select();

    textarea.addEventListener('keydown', ev => {
      if (ev.isComposing) return;
      if (ev.key === 'Escape') {
        ev.preventDefault();
        this.closeInlineEditor(false);
        this.onStatus('已取消本次文字修改。');
      } else if (ev.key === 'Enter' && (ev.metaKey || ev.ctrlKey)) {
        ev.preventDefault();
        this.closeInlineEditor(true);
      }
    });
    textarea.addEventListener('blur', () => {
      if (this.inlineEditor?.textarea === textarea) this.closeInlineEditor(true);
    });
    this.onStatus('正在原位输入文字：Enter 换行，Cmd/Ctrl+Enter 或点外部确认，Esc 撤销。');
  }

  positionInlineEditor() {
    if (!this.inlineEditor) return;
    const { el, textarea, fontSize } = this.inlineEditor;
    const box = this.getRootBBox(el);
    if (!box) return;
    const px = this.rootToOverlayPx(box);
    textarea.style.left = Math.max(0, px.left - 4) + 'px';
    textarea.style.top = Math.max(0, px.top - 4) + 'px';
    textarea.style.width = Math.max(120, px.width + 24) + 'px';
    textarea.style.minHeight = Math.max(32, px.height + 16) + 'px';
    textarea.style.fontSize = Math.max(10, fontSize * this.scale) + 'px';
    textarea.style.lineHeight = '1.35';
  }

  closeInlineEditor(commit) {
    if (!this.inlineEditor) return;
    const { el, id, textarea, initialText, wrap, maxWidth } = this.inlineEditor;
    this.inlineEditor = null;
    const nextText = textarea.value;
    textarea.remove();
    el.style.visibility = '';
    if (commit && nextText !== initialText) {
      if (!nextText.trim()) {
        this.onStatus('文字不能为空；如需移除文本框请按 Delete 删除。');
        return;
      }
      this.applyTextEdit(id, nextText, { wrap, maxWidth });
    }
    this.renderOverlay();
  }

  // ---- High-level Programmatic Mutations (called by Panel & Shortcuts) ---

  applyTextEdit(id, text, { wrap = false, maxWidth = null, lineHeight = null } = {}) {
    const el = this.getElement(id);
    if (!el || localTag(el) !== 'text' || !text.trim()) return;
    const style = window.getComputedStyle(el);
    const fontSize = parseNum(el.getAttribute('font-size') || style.fontSize, 16);
    const fontFamily = el.getAttribute('font-family') || style.fontFamily || 'PingFang SC';
    const fontWeight = el.getAttribute('font-weight') || style.fontWeight || 'normal';
    const box = this.getRootBBox(el);
    const effectiveWidth = wrap ? Math.max(40, maxWidth || (box ? box.width + 12 : 360)) : 0;
    const lines = wrapTextClient(text, { fontSize, fontFamily, fontWeight, maxWidth: effectiveWidth });

    const existingTspans = [...el.children].filter(ch => localTag(ch) === 'tspan');
    if (lines.length === 1 && !existingTspans.length) {
      el.textContent = lines[0];
    } else if (lines.length === 1 && existingTspans.length === 1) {
      existingTspans[0].textContent = lines[0];
    } else {
      const baseX = el.getAttribute('x') ?? existingTspans[0]?.getAttribute('x') ?? '0';
      const firstY = !el.hasAttribute('y') ? existingTspans[0]?.getAttribute('y') : null;
      const stepDy = extractLineStep(el, fontSize, lineHeight);
      const keepAttrs = {};
      if (existingTspans[0]) {
        for (const attr of existingTspans[0].attributes) {
          if (!['x', 'y', 'dx', 'dy', 'id', 'data-edit-id'].includes(attr.name) && !attr.name.startsWith('data-studio-')) {
            keepAttrs[attr.name] = attr.value;
          }
        }
      }
      el.textContent = '';
      lines.forEach((line, idx) => {
        const ts = document.createElementNS(SVG_NS, 'tspan');
        for (const [k, v] of Object.entries(keepAttrs)) ts.setAttribute(k, v);
        ts.setAttribute('x', String(baseX));
        if (idx === 0 && firstY != null) ts.setAttribute('y', String(firstY));
        ts.setAttribute('dy', idx > 0 ? fmtNum(stepDy) : '0');
        ts.textContent = line;
        el.appendChild(ts);
      });
    }

    const op = { type: 'set_text', target: id, text };
    if (wrap) {
      op.wrap = true;
      op.maxWidth = Math.round(effectiveWidth);
    }
    if (lineHeight) op.lineHeight = Number(lineHeight);
    this.store.recordSlideMutation([op], this.serializeSvg(), { label: 'text' });
    this.renderOverlay();
  }

  previewStyle(ids, attrs) {
    this.clearStylePreview();
    const snapshots = [];
    const keys = Object.keys(attrs);
    for (const id of ids) {
      const el = this.getElement(id);
      if (!el || el.getAttribute('data-studio-locked') === 'true') continue;
      const snap = {
        el,
        style: el.getAttribute('style'),
        attrs: keys.map(k => [k, el.hasAttribute(k) ? el.getAttribute(k) : null]),
        tspans: [],
      };
      stripInlineStyle(el, keys);
      for (const [k, v] of Object.entries(attrs)) {
        el.setAttribute(k, String(v));
      }
      if (localTag(el) === 'text') {
        const textKeys = keys.filter(k => TEXT_STYLE_INHERIT_ATTRS.has(k));
        for (const ch of el.children) {
          if (localTag(ch) !== 'tspan') continue;
          snap.tspans.push({
            el: ch,
            style: ch.getAttribute('style'),
            attrs: textKeys.map(k => [k, ch.hasAttribute(k) ? ch.getAttribute(k) : null]),
          });
          stripInlineStyle(ch, textKeys);
          for (const k of textKeys) {
            if (ch.hasAttribute(k)) ch.setAttribute(k, String(attrs[k]));
          }
        }
      }
      snapshots.push(snap);
    }
    if (snapshots.length) this._stylePreview = snapshots;
  }

  clearStylePreview() {
    if (!this._stylePreview) return;
    const restoreNode = snap => {
      if (!snap.el?.isConnected) return;
      if (snap.style === null) snap.el.removeAttribute('style');
      else snap.el.setAttribute('style', snap.style);
      for (const [k, v] of snap.attrs) {
        if (v === null) snap.el.removeAttribute(k);
        else snap.el.setAttribute(k, v);
      }
    };
    for (const snap of this._stylePreview) {
      restoreNode(snap);
      for (const ts of snap.tspans) restoreNode(ts);
    }
    this._stylePreview = null;
  }

  applyStyle(ids, attrs) {
    this.clearStylePreview();
    const ops = [];
    for (const id of ids) {
      const el = this.getElement(id);
      if (!el || el.getAttribute('data-studio-locked') === 'true') continue;
      stripInlineStyle(el, Object.keys(attrs));
      for (const [k, v] of Object.entries(attrs)) {
        el.setAttribute(k, String(v));
      }
      if (localTag(el) === 'text') {
        for (const ch of el.children) {
          if (localTag(ch) !== 'tspan') continue;
          const textKeys = Object.keys(attrs).filter(k => TEXT_STYLE_INHERIT_ATTRS.has(k));
          stripInlineStyle(ch, textKeys);
          for (const k of textKeys) {
            if (ch.hasAttribute(k)) ch.setAttribute(k, String(attrs[k]));
          }
        }
      }
      ops.push({ type: 'set_style', target: id, attrs: { ...attrs } });
    }
    if (ops.length) {
      this.store.recordSlideMutation(ops, this.serializeSvg(), { label: 'style' });
      this.renderOverlay();
    }
  }

  applyReplaceImage(id, { assetToken, previewUrl, fit = 'slice' }) {
    const el = this.getElement(id);
    const img = findImageInside(el);
    if (!img) {
      this.onStatus('所选对象不是图片元素。');
      return;
    }
    img.removeAttributeNS(XLINK_NS, 'href');
    img.setAttribute('href', previewUrl);
    img.setAttribute('preserveAspectRatio', `xMidYMid ${fit}`);
    const targetId = img.getAttribute('data-edit-id') || id;
    this.store.recordSlideMutation(
      [{ type: 'replace_image', target: targetId, assetToken, fit }],
      this.serializeSvg(),
      { label: 'replace-image' },
    );
    this.renderOverlay();
  }

  nudgeSelection(dRootX, dRootY) {
    const selected = this.getSelectedElements();
    if (!selected.length) return;
    const topSelected = selected.filter(el => !selected.some(other => other !== el && other.contains(el)));
    const ops = [];
    for (const el of topSelected) {
      const id = el.getAttribute('data-edit-id');
      const { dx, dy } = this.rootDeltaToParentLocal(el, dRootX, dRootY);
      const rdx = Math.round(dx * 100) / 100;
      const rdy = Math.round(dy * 100) / 100;
      const clip = localTag(el) === 'image' ? exclusiveClipShape(this.svg, el) : null;
      if (shiftBasicShapeDom(el, rdx, rdy)) {
        if (clip) shiftBasicShapeDom(clip, rdx, rdy);
      } else {
        applyMatrixDom(el, new DOMMatrix().translate(rdx, rdy));
      }
      ops.push({ type: 'move', target: id, dx: rdx, dy: rdy });
    }
    if (ops.length) {
      this.store.recordSlideMutation(ops, this.serializeSvg(), { label: 'nudge' });
      this.renderOverlay();
    }
  }

  setNumericGeometry(id, nextBox) {
    const el = this.getElement(id);
    if (!el) return;
    const cur = this.getRootBBox(el);
    if (!cur) return;
    const dxRoot = (nextBox.x ?? cur.x) - cur.x;
    const dyRoot = (nextBox.y ?? cur.y) - cur.y;
    const nw = Math.max(MIN_BOX_SIZE, nextBox.width ?? cur.width);
    const nh = Math.max(MIN_BOX_SIZE, nextBox.height ?? cur.height);
    const sizeChanged = Math.abs(nw - cur.width) > 0.25 || Math.abs(nh - cur.height) > 0.25;
    if (!sizeChanged) {
      if (Math.abs(dxRoot) > 0.25 || Math.abs(dyRoot) > 0.25) this.nudgeSelection(dxRoot, dyRoot);
      return;
    }
    const tag = localTag(el);
    const clip = tag === 'image' ? exclusiveClipShape(this.svg, el) : null;
    const canDirectBox = (tag === 'rect' || tag === 'image') && !el.getAttribute('transform')
      && !hasAncestorTransform(el, this.svg);
    let op;
    if (canDirectBox) {
      const fx = nextBox.x ?? cur.x;
      const fy = nextBox.y ?? cur.y;
      el.setAttribute('x', fmtNum(fx));
      el.setAttribute('y', fmtNum(fy));
      el.setAttribute('width', fmtNum(nw));
      el.setAttribute('height', fmtNum(nh));
      if (clip) {
        const ctag = localTag(clip);
        if (ctag === 'rect') {
          clip.setAttribute('x', fmtNum(fx));
          clip.setAttribute('y', fmtNum(fy));
          clip.setAttribute('width', fmtNum(nw));
          clip.setAttribute('height', fmtNum(nh));
        } else if (ctag === 'circle') {
          clip.setAttribute('cx', fmtNum(fx + nw / 2));
          clip.setAttribute('cy', fmtNum(fy + nh / 2));
          clip.setAttribute('r', fmtNum(Math.min(nw, nh) / 2));
        } else if (ctag === 'ellipse') {
          clip.setAttribute('cx', fmtNum(fx + nw / 2));
          clip.setAttribute('cy', fmtNum(fy + nh / 2));
          clip.setAttribute('rx', fmtNum(nw / 2));
          clip.setAttribute('ry', fmtNum(nh / 2));
        }
      }
      op = { type: 'resize', target: id, x: fx, y: fy, width: nw, height: nh };
    } else {
      const sx = Math.max(0.05, Math.min(20, nw / cur.width));
      const sy = Math.max(0.05, Math.min(20, nh / cur.height));
      const anchor = this.rootPointToParentLocal(el, cur.x, cur.y);
      const { dx, dy } = this.rootDeltaToParentLocal(el, dxRoot, dyRoot);
      const mat = new DOMMatrix().translate(anchor.x + dx, anchor.y + dy).scale(sx, sy).translate(-anchor.x, -anchor.y);
      applyMatrixDom(el, mat);
      op = {
        type: 'resize', target: id,
        sx: Math.round(sx * 10000) / 10000, sy: Math.round(sy * 10000) / 10000,
        ax: Math.round(anchor.x * 100) / 100, ay: Math.round(anchor.y * 100) / 100,
        dx: Math.round(dx * 100) / 100, dy: Math.round(dy * 100) / 100,
      };
    }
    this.store.recordSlideMutation([op], this.serializeSvg(), { label: 'geometry' });
    this.renderOverlay();
  }

  reorderLayer(action) {
    const selected = this.getSelectedElements();
    if (!selected.length) return;
    const ops = [];
    for (const el of selected) {
      const id = el.getAttribute('data-edit-id');
      const parent = el.parentElement;
      if (!parent) continue;
      const siblings = [...parent.children].filter(ch => !NON_VISUAL_TAGS.has(localTag(ch)));
      const pos = siblings.indexOf(el);
      if (pos < 0 || siblings.length < 2) continue;
      let minIdx = 0;
      while (minIdx < siblings.length && (siblings[minIdx].getAttribute('data-pptx-role') || '').toLowerCase() === 'background') {
        if (siblings[minIdx] === el) break;
        minIdx += 1;
      }
      if (action === 'front') {
        parent.appendChild(el);
      } else if (action === 'back') {
        const anchor = siblings[minIdx];
        if (anchor && anchor !== el) parent.insertBefore(el, anchor);
      } else if (action === 'forward' && pos + 1 < siblings.length) {
        const next = siblings[pos + 1];
        parent.insertBefore(el, next.nextSibling);
      } else if (action === 'backward' && pos > minIdx) {
        parent.insertBefore(el, siblings[pos - 1]);
      } else {
        continue;
      }
      ops.push({ type: 'reorder_layer', target: id, action });
    }
    if (ops.length) {
      this.store.recordSlideMutation(ops, this.serializeSvg(), { label: 'layer' });
      this.renderOverlay();
    }
  }

  duplicateSelection() {
    const selected = this.getSelectedElements();
    if (!selected.length) return;
    const topSelected = selected.filter(el => !selected.some(other => other !== el && other.contains(el)));
    if (topSelected.some(el => el.hasAttribute('data-studio-protected'))) {
      this.onStatus('原生图表或表格暂不支持直接复制。');
      return;
    }
    const ops = [];
    const nextIds = [];
    for (const el of topSelected) {
      const id = el.getAttribute('data-edit-id');
      const newId = this.store.nextDupId();
      const clone = el.cloneNode(true);
      for (const desc of clone.querySelectorAll('[data-edit-id]')) desc.removeAttribute('data-edit-id');
      clone.setAttribute('data-edit-id', newId);
      const movedBasic = shiftBasicShapeDom(clone, 20, 20);
      if (!movedBasic) applyMatrixDom(clone, new DOMMatrix().translate(20, 20));
      const clipAttr = (clone.getAttribute('clip-path') || '').trim();
      const clipMatch = clipAttr.match(/^url\(\s*['"]?#([^)'"\s]+)['"]?\s*\)$/);
      if (clipMatch && movedBasic) {
        const origCp = this.svg.querySelector(`clipPath[id="${CSS.escape(clipMatch[1])}"]`);
        if (origCp && (origCp.getAttribute('clipPathUnits') || '').trim() !== 'objectBoundingBox') {
          const cpClone = origCp.cloneNode(true);
          const newClipId = `${clipMatch[1]}_${newId}`;
          cpClone.setAttribute('id', newClipId);
          for (const sh of cpClone.children) {
            if (!shiftBasicShapeDom(sh, 20, 20)) applyMatrixDom(sh, new DOMMatrix().translate(20, 20));
          }
          origCp.parentElement?.insertBefore(cpClone, origCp.nextSibling);
          clone.setAttribute('clip-path', `url(#${newClipId})`);
        }
      }
      el.parentElement?.insertBefore(clone, el.nextSibling);
      ops.push({ type: 'duplicate', target: id, newId, dx: 20, dy: 20 });
      nextIds.push(newId);
    }
    if (ops.length) {
      this.store.recordSlideMutation(ops, this.serializeSvg(), { label: 'duplicate', nextSelection: nextIds });
      this.renderOverlay();
    }
  }

  deleteSelection() {
    const selected = this.getSelectedElements();
    if (!selected.length) return;
    const topSelected = selected.filter(el => !selected.some(other => other !== el && other.contains(el)));
    const ops = [];
    for (const el of topSelected) {
      const id = el.getAttribute('data-edit-id');
      el.remove();
      ops.push({ type: 'delete', target: id });
    }
    if (ops.length) {
      this.store.recordSlideMutation(ops, this.serializeSvg(), { label: 'delete', nextSelection: [] });
      this.renderOverlay();
    }
  }

  alignSelection(mode) {
    const selected = this.getSelectedElements();
    const topSelected = selected.filter(el => !selected.some(other => other !== el && other.contains(el)));
    if (topSelected.length < 2) return;
    const items = topSelected.map(el => ({ el, id: el.getAttribute('data-edit-id'), box: this.getRootBBox(el) })).filter(it => it.box);
    if (items.length < 2) return;

    const minX = Math.min(...items.map(i => i.box.x));
    const maxX = Math.max(...items.map(i => i.box.x + i.box.width));
    const midX = (minX + maxX) / 2;
    const minY = Math.min(...items.map(i => i.box.y));
    const maxY = Math.max(...items.map(i => i.box.y + i.box.height));
    const midY = (minY + maxY) / 2;

    const shifts = new Map();
    if (mode === 'distribute-h' || mode === 'distribute-v') {
      const horiz = mode === 'distribute-h';
      const sorted = [...items].sort((a, b) => horiz ? a.box.x - b.box.x : a.box.y - b.box.y);
      if (sorted.length < 3) return;
      const totalSpan = horiz
        ? (sorted.at(-1).box.x + sorted.at(-1).box.width) - sorted[0].box.x
        : (sorted.at(-1).box.y + sorted.at(-1).box.height) - sorted[0].box.y;
      const sumSizes = sorted.reduce((acc, it) => acc + (horiz ? it.box.width : it.box.height), 0);
      const gap = (totalSpan - sumSizes) / (sorted.length - 1);
      let cursor = horiz ? sorted[0].box.x : sorted[0].box.y;
      for (const it of sorted) {
        const dx = horiz ? cursor - it.box.x : 0;
        const dy = horiz ? 0 : cursor - it.box.y;
        shifts.set(it, { dx, dy });
        cursor += (horiz ? it.box.width : it.box.height) + gap;
      }
    } else {
      for (const it of items) {
        let dx = 0; let dy = 0;
        if (mode === 'left') dx = minX - it.box.x;
        else if (mode === 'center-x') dx = midX - (it.box.x + it.box.width / 2);
        else if (mode === 'right') dx = maxX - (it.box.x + it.box.width);
        else if (mode === 'top') dy = minY - it.box.y;
        else if (mode === 'center-y') dy = midY - (it.box.y + it.box.height / 2);
        else if (mode === 'bottom') dy = maxY - (it.box.y + it.box.height);
        shifts.set(it, { dx, dy });
      }
    }

    const ops = [];
    for (const [it, { dx: rdx, dy: rdy }] of shifts.entries()) {
      if (Math.abs(rdx) < 0.2 && Math.abs(rdy) < 0.2) continue;
      const { dx, dy } = this.rootDeltaToParentLocal(it.el, rdx, rdy);
      const cx = Math.round(dx * 100) / 100;
      const cy = Math.round(dy * 100) / 100;
      const clip = localTag(it.el) === 'image' ? exclusiveClipShape(this.svg, it.el) : null;
      if (shiftBasicShapeDom(it.el, cx, cy)) {
        if (clip) shiftBasicShapeDom(clip, cx, cy);
      } else {
        applyMatrixDom(it.el, new DOMMatrix().translate(cx, cy));
      }
      ops.push({ type: 'move', target: it.id, dx: cx, dy: cy });
    }
    if (ops.length) {
      this.store.recordSlideMutation(ops, this.serializeSvg(), { label: 'align' });
      this.renderOverlay();
    }
  }

  selectParentGroup() {
    const selected = this.getSelectedElements();
    if (selected.length !== 1) return false;
    const parent = parentGroupOf(selected[0], this.svg);
    if (!parent) return false;
    this.store.setSelection([parent.getAttribute('data-edit-id')]);
    return true;
  }

  // ---- Overlay Rendering -------------------------------------------------

  renderOverlay() {
    if (!this.overlay) return;
    // Keep inline textarea alive if open
    const preserved = this.inlineEditor?.textarea || null;
    this.overlay.replaceChildren();
    if (preserved) this.overlay.append(preserved);
    if (!this.svg) return;

    // 1. Hover highlight
    if (this.hoverId && !this.store.selectedIds.has(this.hoverId) && !this.interaction) {
      const hoverEl = this.getElement(this.hoverId);
      const box = hoverEl && this.getRootBBox(hoverEl);
      if (box) {
        const px = this.rootToOverlayPx(box);
        const div = document.createElement('div');
        div.className = 'sse-hover-box';
        div.style.cssText = `left:${px.left}px;top:${px.top}px;width:${px.width}px;height:${px.height}px`;
        this.overlay.append(div);
      }
    }

    // 2. Selection box & 8 handles
    const selected = this.getSelectedElements();
    if (selected.length && !this.inlineEditor) {
      const union = this.getSelectionBBox(selected);
      if (union) {
        const px = this.rootToOverlayPx(union);
        const boxEl = document.createElement('div');
        boxEl.className = 'sse-select-box' + (selected.length === 1 && selected[0].hasAttribute('data-studio-protected') ? ' is-protected' : '');
        boxEl.style.cssText = `left:${px.left}px;top:${px.top}px;width:${px.width}px;height:${px.height}px`;

        if (selected.length === 1) {
          const compact = px.width < 52 || px.height < 28;
          const dirs = compact ? ['nw', 'ne', 'se', 'sw'] : ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'];
          for (const dir of dirs) {
            const h = document.createElement('div');
            h.className = `sse-handle sse-handle-${dir}`;
            h.dataset.handle = dir;
            boxEl.append(h);
          }
        }
        if (this.interaction?.type === 'resize') {
          const badge = document.createElement('span');
          badge.className = 'sse-size-badge';
          badge.textContent = `${Math.round(union.width)} × ${Math.round(union.height)}`;
          boxEl.append(badge);
        }
        this.overlay.append(boxEl);

        if (selected.length > 1) {
          for (const el of selected) {
            const b = this.getRootBBox(el);
            if (!b) continue;
            const ipx = this.rootToOverlayPx(b);
            const itemBox = document.createElement('div');
            itemBox.className = 'sse-multi-item-box';
            itemBox.style.cssText = `left:${ipx.left}px;top:${ipx.top}px;width:${ipx.width}px;height:${ipx.height}px`;
            this.overlay.append(itemBox);
          }
        }
      }
    }

    // 3. Smart alignment guides
    for (const guide of this.activeGuides) {
      const line = document.createElement('div');
      line.className = `sse-guide sse-guide-${guide.axis}`;
      if (guide.axis === 'x') {
        line.style.left = ((guide.pos - this.canvasBox.x) * this.scale) + 'px';
      } else {
        line.style.top = ((guide.pos - this.canvasBox.y) * this.scale) + 'px';
      }
      this.overlay.append(line);
    }

    // 4. Rubber-band selection box
    if (this.interaction?.type === 'rubber') {
      const { start, end } = this.interaction;
      const box = {
        x: Math.min(start.x, end.x),
        y: Math.min(start.y, end.y),
        width: Math.abs(end.x - start.x),
        height: Math.abs(end.y - start.y),
      };
      const px = this.rootToOverlayPx(box);
      const rb = document.createElement('div');
      rb.className = 'sse-rubber-band';
      rb.style.cssText = `left:${px.left}px;top:${px.top}px;width:${px.width}px;height:${px.height}px`;
      this.overlay.append(rb);
    }
  }

  // ---- Context Menu & Overlap Picker -------------------------------------

  _showContextMenu(clientX, clientY, hits) {
    const menu = this.contextMenu;
    menu.replaceChildren();

    const addAction = (label, handler, { danger = false } = {}) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'sse-ctx-item' + (danger ? ' is-danger' : '');
      btn.textContent = label;
      btn.onclick = () => { this.closeContextMenu(); handler(); };
      menu.append(btn);
    };

    const selected = this.getSelectedElements();
    if (selected.length) {
      if (selected.length === 1 && parentGroupOf(selected[0], this.svg)) {
        addAction('选中父级卡片组', () => this.selectParentGroup());
      }
      addAction('置于顶层', () => this.reorderLayer('front'));
      addAction('上移一层', () => this.reorderLayer('forward'));
      addAction('下移一层', () => this.reorderLayer('backward'));
      addAction('置于底层', () => this.reorderLayer('back'));
      addAction('复制元素', () => this.duplicateSelection());
      addAction('删除元素', () => this.deleteSelection(), { danger: true });
    }

    if (hits.length > 1) {
      const sep = document.createElement('div');
      sep.className = 'sse-ctx-sep';
      sep.textContent = '拾取重叠图层';
      menu.append(sep);
      for (const el of hits.slice(0, 8)) {
        const id = el.getAttribute('data-edit-id');
        const preview = localTag(el) === 'text' ? ` · ${getElementTextValue(el).slice(0, 14)}` : '';
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'sse-ctx-item sse-ctx-layer' + (this.store.selectedIds.has(id) ? ' is-current' : '');
        btn.textContent = elementTypeLabel(el) + preview;
        btn.onmouseenter = () => { this.hoverId = id; this.renderOverlay(); };
        btn.onmouseleave = () => { this.hoverId = null; this.renderOverlay(); };
        btn.onclick = () => {
          this.closeContextMenu();
          this.store.setSelection([id]);
        };
        menu.append(btn);
      }
    }

    if (!menu.childElementCount) return;
    menu.hidden = false;
    const mw = menu.offsetWidth || 190;
    const mh = menu.offsetHeight || 200;
    const left = Math.min(clientX, window.innerWidth - mw - 10);
    const top = Math.min(clientY, window.innerHeight - mh - 10);
    menu.style.left = Math.max(8, left) + 'px';
    menu.style.top = Math.max(8, top) + 'px';
  }

  closeContextMenu() {
    if (this.contextMenu) this.contextMenu.hidden = true;
  }
}

export {
  EditorCanvas,
  elementTypeLabel,
  findImageInside,
  getElementTextValue,
  localTag,
  normalizeColorHex,
  parentGroupOf,
  parseNum,
};

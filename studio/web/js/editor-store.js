// Multi-slide state store, undo/redo history and EditTransaction builder for the visual editor.

const MAX_HISTORY = 80;

function clonePage(page) {
  return {
    ...page,
    canvas: { ...page.canvas },
    ops: page.ops.map(op => ({ ...op, ...(op.attrs ? { attrs: { ...op.attrs } } : {}) })),
  };
}

class EditorStore {
  constructor() {
    this.session = null;
    this.pages = [];
    this.initialOrder = [];
    this.activeClientId = null;
    this.selectedIds = new Set();
    this.zoom = 'fit';
    this.snapEnabled = true;
    this.busy = false;
    this.busyMode = null;
    this.undoStack = [];
    this.redoStack = [];
    this.dupCounter = 0;
    this.listeners = new Set();
  }

  subscribe(fn) {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  emit(reason = 'state') {
    for (const fn of this.listeners) fn(reason, this);
  }

  loadSession(session, initialPageIndex = 0) {
    this.session = {
      projectId: session.projectId,
      title: session.title,
      pptx: session.pptx,
      mode: session.mode,
      native: Boolean(session.native),
      deckVersion: session.deckVersion,
    };
    this.pages = (session.slides || []).map((slide, idx) => ({
      clientId: slide.clientId || `s${idx}`,
      sourceName: slide.name,
      op: 'keep',
      canvas: { ...slide.canvas },
      svg: slide.svg,
      notes: slide.notes || '',
      ops: [],
      dirty: false,
    }));
    this.initialOrder = this.pages.map(p => p.sourceName);
    const clamped = Math.max(0, Math.min(initialPageIndex, this.pages.length - 1));
    this.activeClientId = this.pages[clamped]?.clientId || null;
    this.selectedIds = new Set();
    this.zoom = 'fit';
    this.busy = false;
    this.busyMode = null;
    this.undoStack = [];
    this.redoStack = [];
    this.dupCounter = 0;
    this.emit('session');
  }

  reset() {
    this.session = null;
    this.pages = [];
    this.initialOrder = [];
    this.activeClientId = null;
    this.selectedIds = new Set();
    this.undoStack = [];
    this.redoStack = [];
    this.busy = false;
    this.busyMode = null;
    this.emit('reset');
  }

  activePage() {
    return this.pages.find(p => p.clientId === this.activeClientId) || null;
  }

  activeIndex() {
    return this.pages.findIndex(p => p.clientId === this.activeClientId);
  }

  nextDupId() {
    this.dupCounter += 1;
    return `_dup_${this.dupCounter}`;
  }

  _snapshot(label = '') {
    return {
      label,
      pages: this.pages.map(clonePage),
      activeClientId: this.activeClientId,
      selectedIds: [...this.selectedIds],
    };
  }

  _pushUndo(label = '') {
    this.undoStack.push(this._snapshot(label));
    if (this.undoStack.length > MAX_HISTORY) this.undoStack.shift();
    this.redoStack = [];
  }

  canUndo() {
    return this.undoStack.length > 0 && !this.busy;
  }

  canRedo() {
    return this.redoStack.length > 0 && !this.busy;
  }

  undo() {
    if (!this.canUndo()) return false;
    this.redoStack.push(this._snapshot('redo'));
    const snap = this.undoStack.pop();
    this.pages = snap.pages.map(clonePage);
    this.activeClientId = snap.activeClientId;
    this.selectedIds = new Set(snap.selectedIds);
    this.emit('history');
    return true;
  }

  redo() {
    if (!this.canRedo()) return false;
    this.undoStack.push(this._snapshot('undo'));
    const snap = this.redoStack.pop();
    this.pages = snap.pages.map(clonePage);
    this.activeClientId = snap.activeClientId;
    this.selectedIds = new Set(snap.selectedIds);
    this.emit('history');
    return true;
  }

  selectPage(clientId) {
    if (this.activeClientId === clientId) return;
    if (!this.pages.some(p => p.clientId === clientId)) return;
    this.activeClientId = clientId;
    this.selectedIds = new Set();
    this.emit('page');
  }

  setSelection(ids, { silent = false } = {}) {
    const next = new Set(ids);
    const same = next.size === this.selectedIds.size && [...next].every(id => this.selectedIds.has(id));
    if (same) return;
    this.selectedIds = next;
    if (!silent) this.emit('selection');
  }

  setZoom(value) {
    this.zoom = value;
    this.emit('zoom');
  }

  setSnap(enabled) {
    this.snapEnabled = Boolean(enabled);
    this.emit('snap');
  }

  setBusy(flag, mode = null) {
    this.busy = Boolean(flag);
    this.busyMode = this.busy ? (mode || 'busy') : null;
    this.emit('busy');
  }

  recordSlideMutation(ops, updatedSvg, { label = 'edit', nextSelection = null } = {}) {
    const page = this.activePage();
    if (!page || !ops.length) return;
    this._pushUndo(label);
    page.ops.push(...ops);
    page.svg = updatedSvg;
    page.dirty = true;
    if (nextSelection !== null) this.selectedIds = new Set(nextSelection);
    this.emit('slide-edit');
  }

  reorderPage(fromIndex, toIndex) {
    if (fromIndex === toIndex) return;
    if (fromIndex < 0 || fromIndex >= this.pages.length || toIndex < 0 || toIndex >= this.pages.length) return;
    this._pushUndo('reorder-page');
    const [moved] = this.pages.splice(fromIndex, 1);
    this.pages.splice(toIndex, 0, moved);
    this.emit('pages');
  }

  duplicatePage(index) {
    const src = this.pages[index];
    if (!src) return;
    this._pushUndo('duplicate-page');
    this.dupCounter += 1;
    const copy = clonePage(src);
    copy.clientId = `sdup_${this.dupCounter}`;
    copy.op = 'duplicate';
    copy.dirty = true;
    this.pages.splice(index + 1, 0, copy);
    this.activeClientId = copy.clientId;
    this.selectedIds = new Set();
    this.emit('pages');
  }

  deletePage(index) {
    if (this.pages.length <= 1) return false;
    if (index < 0 || index >= this.pages.length) return false;
    this._pushUndo('delete-page');
    const [removed] = this.pages.splice(index, 1);
    if (this.activeClientId === removed.clientId) {
      const next = this.pages[Math.min(index, this.pages.length - 1)];
      this.activeClientId = next.clientId;
      this.selectedIds = new Set();
    }
    this.emit('pages');
    return true;
  }

  pageOrderChanged() {
    if (this.pages.length !== this.initialOrder.length) return true;
    for (let i = 0; i < this.pages.length; i += 1) {
      if (this.pages[i].sourceName !== this.initialOrder[i] || this.pages[i].op === 'duplicate') {
        return true;
      }
    }
    return false;
  }

  changeSummary() {
    const editedPages = this.pages.filter(p => p.ops.length > 0).length;
    const totalOps = this.pages.reduce((sum, p) => sum + p.ops.length, 0);
    const orderChanged = this.pageOrderChanged();
    return {
      hasChanges: orderChanged || totalOps > 0,
      editedPages,
      totalOps,
      orderChanged,
    };
  }

  buildTransaction() {
    if (!this.session) throw new Error('编辑器会话尚未加载。');
    const pagePlan = this.pages.map(p => ({
      op: p.op,
      source: p.sourceName,
      clientId: p.clientId,
    }));
    const slideOps = {};
    for (const p of this.pages) {
      if (p.ops.length > 0) {
        const compacted = coalesceSlideOps(p.ops);
        if (compacted.length > 0) slideOps[p.clientId] = compacted;
      }
    }
    return {
      action: 'visual_edit',
      pptx: this.session.pptx,
      deckVersion: this.session.deckVersion,
      pagePlan,
      slideOps,
    };
  }
}

function coalesceSlideOps(ops) {
  const out = [];
  for (const raw of ops) {
    const op = raw.attrs ? { ...raw, attrs: { ...raw.attrs } } : { ...raw };
    const prev = out[out.length - 1];
    if (prev && prev.target === op.target && prev.type === op.type) {
      if (op.type === 'move') {
        prev.dx = Math.round(((Number(prev.dx) || 0) + (Number(op.dx) || 0)) * 100) / 100;
        prev.dy = Math.round(((Number(prev.dy) || 0) + (Number(op.dy) || 0)) * 100) / 100;
        if (Math.abs(prev.dx) < 0.01 && Math.abs(prev.dy) < 0.01) out.pop();
        continue;
      }
      if (op.type === 'set_style' && prev.attrs && op.attrs) {
        prev.attrs = { ...prev.attrs, ...op.attrs };
        continue;
      }
      if (op.type === 'set_text') {
        out[out.length - 1] = op;
        continue;
      }
    }
    out.push(op);
  }
  return out;
}

export { EditorStore };

// Shared creation options and preview selection state.

const DEFAULT_OPTIONS = {
  visualStyle: 'auto',
  deliveryPurpose: 'balanced',
  narrativeMode: 'auto',
  imageUsage: ['web', 'provided'],
  iconStyle: 'auto',
  speakerNotes: true,
  nativeCharts: true,
  visualReview: false,
  animations: 'fade',
  narrationAudio: false,
  narrationVoice: 'auto'
};

const S = {
  mode: 'dialog',
  sources: [],
  urls: [],
  templates: [],
  pages: null,
  ratio: 'ppt169',
  options: { ...DEFAULT_OPTIONS, imageUsage: [...DEFAULT_OPTIONS.imageUsage] }
};

const TERMINAL_STATES = new Set(['done', 'failed', 'cancelled']);

const previewState = {
  creationPage: null,
  creationCompareMode: 'rebuilt',
  creationFilmstripKey: '',
  creationLastPageCount: 0,
  lightboxOwner: 'production',
};

export {
  DEFAULT_OPTIONS,
  S,
  TERMINAL_STATES,
  previewState,
};

// Step 3: Interactive Image Intervention & Multi-Run Model Output Comparison

const OP_META = [
  { id: 'mask', name: '局部遮挡', sub: '纯色覆盖选区', supportsBox: true, supportsRegion: false },
  { id: 'blur', name: '高斯模糊', sub: '支持局部框选', supportsBox: false, supportsRegion: true },
  { id: 'crop_resize', name: '裁剪缩放', sub: '保留选区并还原尺寸', supportsBox: true, supportsRegion: false },
  { id: 'grayscale', name: '灰度化', sub: '支持局部框选', supportsBox: false, supportsRegion: true },
  { id: 'color_jitter', name: '色彩抖动', sub: '亮度/色调微调', supportsBox: false, supportsRegion: true },
  { id: 'solarize', name: '曝光反转', sub: '支持局部框选', supportsBox: false, supportsRegion: true },
  { id: 'posterize', name: '色调分离', sub: '降低色深', supportsBox: false, supportsRegion: true },
  { id: 'rotate', name: '图像旋转', sub: '整图旋转填黑', supportsBox: false, supportsRegion: false },
  { id: 'horizontal_flip', name: '水平翻转', sub: '左右镜像', supportsBox: false, supportsRegion: false },
  { id: 'vertical_flip', name: '垂直翻转', sub: '上下镜像', supportsBox: false, supportsRegion: false },
];

const OP_LABELS = Object.fromEntries(OP_META.map((o) => [o.id, o.name]));

const s3 = {
  caseData: null,        // current case object from /api/interventions/cases
  stageMode: 'original', // original | variant | split
  selectedOp: 'mask',
  opParams: {
    mask: { colorHex: '#000000' },
    blur: { radius: 4 },
    crop_resize: {},
    grayscale: {},
    color_jitter: { brightness: 1.2, hue: 0 },
    solarize: { threshold: 128 },
    posterize: { bits: 4 },
    rotate: { angle: 15 },
    horizontal_flip: {},
    vertical_flip: {},
  },
  selectionBox: null,    // [x1, y1, x2, y2] in original image pixels
  suspiciousRegions: [], // optional boxes handed over from Step 1
  queue: [],             // pending multi-step operations
  variants: [],          // generated variants for current case
  activeVariantId: null,
  comparisons: [],       // all comparison runs for current case
  comparing: false,
  reviewsByComp: {},     // comparison_id -> latest review
  dragging: false,
  dragStart: null,
};

function hexToRgb(hex) {
  const clean = (hex || '#000000').replace('#', '');
  return [
    parseInt(clean.slice(0, 2), 16) || 0,
    parseInt(clean.slice(2, 4), 16) || 0,
    parseInt(clean.slice(4, 6), 16) || 0,
  ];
}

function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function summarizeOp(step) {
  const name = OP_LABELS[step.operation] || step.operation;
  const parts = [name];
  if (step.params) {
    if (step.params.box) parts.push(`框[${step.params.box.join(',')}]`);
    if (step.params.radius !== undefined) parts.push(`r=${step.params.radius}`);
    if (step.params.angle !== undefined) parts.push(`${step.params.angle}°`);
    if (step.params.brightness !== undefined) parts.push(`亮=${step.params.brightness},调=${step.params.hue ?? 0}`);
    if (step.params.threshold !== undefined) parts.push(`阈=${step.params.threshold}`);
    if (step.params.bits !== undefined) parts.push(`${step.params.bits}bit`);
  }
  if (step.region) parts.push(`局部[${step.region.join(',')}]`);
  return parts.join(' ');
}

function buildCurrentOpSpec() {
  const meta = OP_META.find((o) => o.id === s3.selectedOp);
  const p = s3.opParams[s3.selectedOp] || {};
  const spec = { operation: s3.selectedOp, params: {} };

  if (s3.selectedOp === 'mask') {
    spec.params.color = hexToRgb(p.colorHex);
    if (s3.selectionBox) spec.params.box = [...s3.selectionBox];
  } else if (s3.selectedOp === 'crop_resize') {
    if (s3.selectionBox) spec.params.box = [...s3.selectionBox];
  } else if (s3.selectedOp === 'blur') {
    spec.params.radius = Number(p.radius ?? 4);
  } else if (s3.selectedOp === 'rotate') {
    spec.params.angle = Number(p.angle ?? 15);
  } else if (s3.selectedOp === 'color_jitter') {
    spec.params.brightness = Number(p.brightness ?? 1.2);
    spec.params.hue = Number(p.hue ?? 0);
  } else if (s3.selectedOp === 'solarize') {
    spec.params.threshold = Number(p.threshold ?? 128);
  } else if (s3.selectedOp === 'posterize') {
    spec.params.bits = Number(p.bits ?? 4);
  }

  if (meta?.supportsRegion && s3.selectionBox) {
    spec.region = [...s3.selectionBox];
  }
  return spec;
}

function renderOpGrid() {
  const grid = document.getElementById('s3-op-grid');
  grid.innerHTML = OP_META.map((op) => {
    const active = op.id === s3.selectedOp ? 'active' : '';
    return `<button class="op-btn ${active}" type="button" data-op="${op.id}" aria-pressed="${Boolean(active)}" title="${op.sub}">
      <span class="op-btn-title">${op.name}</span>
    </button>`;
  }).join('');

  grid.querySelectorAll('.op-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      s3.selectedOp = btn.getAttribute('data-op');
      renderOpGrid();
      grid.querySelector('.op-btn.active')?.focus();
      renderOpParams();
    });
  });
}

function renderOpParams() {
  const box = document.getElementById('s3-op-params');
  const op = s3.selectedOp;
  const p = s3.opParams[op];
  const meta = OP_META.find((o) => o.id === op);

  let html = '';
  if (op === 'mask') {
    html += `<div class="param-row">
      <label for="p-mask-color">遮挡颜色</label>
      <input type="color" id="p-mask-color" value="${p.colorHex}" />
    </div>`;
  } else if (op === 'blur') {
    html += `<div class="param-row">
      <label for="p-blur-radius">模糊半径 (<span id="p-blur-val">${p.radius}</span>)</label>
      <input type="range" id="p-blur-radius" min="0" max="30" step="0.5" value="${p.radius}" />
    </div>`;
  } else if (op === 'rotate') {
    html += `<div class="param-row">
      <label for="p-rot-angle">旋转角度 (<span id="p-rot-val">${p.angle}°</span>)</label>
      <input type="range" id="p-rot-angle" min="-180" max="180" step="1" value="${p.angle}" />
    </div>`;
  } else if (op === 'color_jitter') {
    html += `<div class="param-row">
      <label for="p-cj-br">亮度 (<span id="p-br-val">${p.brightness}</span>)</label>
      <input type="range" id="p-cj-br" min="0.1" max="3.0" step="0.1" value="${p.brightness}" />
    </div>
    <div class="param-row">
      <label for="p-cj-hue">色调偏移 (<span id="p-hue-val">${p.hue}</span>)</label>
      <input type="range" id="p-cj-hue" min="-0.5" max="0.5" step="0.05" value="${p.hue}" />
    </div>`;
  } else if (op === 'solarize') {
    html += `<div class="param-row">
      <label for="p-sol-th">反转阈值 (<span id="p-sol-val">${p.threshold}</span>)</label>
      <input type="range" id="p-sol-th" min="0" max="256" step="1" value="${p.threshold}" />
    </div>`;
  } else if (op === 'posterize') {
    html += `<div class="param-row">
      <label for="p-pos-bits">保留位数 (<span id="p-pos-val">${p.bits} bit</span>)</label>
      <input type="range" id="p-pos-bits" min="1" max="8" step="1" value="${p.bits}" />
    </div>`;
  }

  const hasSelection = s3.selectionBox && (meta.supportsBox || meta.supportsRegion);
  const scope = hasSelection ? '作用于选区' : meta.supportsBox ? '未框选时自动选择区域' : '作用于整图';
  html += `<span class="side-meta">${scope}</span>`;

  box.innerHTML = html;

  const bind = (id, cb) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener('input', (e) => cb(e.target.value));
  };
  bind('p-mask-color', (v) => { p.colorHex = v; });
  bind('p-blur-radius', (v) => { p.radius = Number(v); document.getElementById('p-blur-val').textContent = v; });
  bind('p-rot-angle', (v) => { p.angle = Number(v); document.getElementById('p-rot-val').textContent = `${v}°`; });
  bind('p-cj-br', (v) => { p.brightness = Number(v); document.getElementById('p-br-val').textContent = v; });
  bind('p-cj-hue', (v) => { p.hue = Number(v); document.getElementById('p-hue-val').textContent = v; });
  bind('p-sol-th', (v) => { p.threshold = Number(v); document.getElementById('p-sol-val').textContent = v; });
  bind('p-pos-bits', (v) => { p.bits = Number(v); document.getElementById('p-pos-val').textContent = `${v} bit`; });
}

function updateRegionBar() {
  const info = document.getElementById('s3-region-info');
  document.getElementById('s3-btn-clear-region').hidden = !s3.selectionBox;
  if (!s3.selectionBox) {
    info.textContent = '';
  } else {
    const [x1, y1, x2, y2] = s3.selectionBox;
    info.textContent = `选区 ${x2 - x1} × ${y2 - y1} px · [${x1}, ${y1}, ${x2}, ${y2}]`;
  }
  renderOpParams();
  renderSelectionOverlay();
}

function renderSelectionOverlay() {
  const rectEl = document.getElementById('s3-selection-rect');
  const img = document.getElementById('s3-img-display');
  if (!s3.caseData || !s3.selectionBox || !canSelectRegion() || !img.clientWidth) {
    rectEl.classList.add('hidden');
    return;
  }
  const scaleX = img.clientWidth / s3.caseData.width;
  const scaleY = img.clientHeight / s3.caseData.height;
  const [x1, y1, x2, y2] = s3.selectionBox;
  rectEl.style.left = `${x1 * scaleX}px`;
  rectEl.style.top = `${y1 * scaleY}px`;
  rectEl.style.width = `${(x2 - x1) * scaleX}px`;
  rectEl.style.height = `${(y2 - y1) * scaleY}px`;
  rectEl.classList.remove('hidden');
}

function renderSuspiciousOverlays() {
  const layer = document.getElementById('s3-suspicious-layer');
  const img = document.getElementById('s3-img-display');
  if (!s3.caseData || !canSelectRegion() || !s3.suspiciousRegions.length || !img.clientWidth) {
    layer.innerHTML = '';
    return;
  }
  const scaleX = img.clientWidth / s3.caseData.width;
  const scaleY = img.clientHeight / s3.caseData.height;
  layer.innerHTML = s3.suspiciousRegions.slice(0, 12).map((r, i) => {
    const [x1, y1, x2, y2] = r.box_xyxy || [0, 0, 0, 0];
    return `<div class="suspicious-box" data-ridx="${i}"
      style="left:${x1 * scaleX}px;top:${y1 * scaleY}px;width:${Math.max(4, (x2 - x1) * scaleX)}px;height:${Math.max(4, (y2 - y1) * scaleY)}px"
      title="点击一键选中此可疑区域">
      <span class="suspicious-tag">可疑#${i + 1}</span>
    </div>`;
  }).join('');

  layer.querySelectorAll('.suspicious-box').forEach((el) => {
    el.addEventListener('mousedown', (e) => e.stopPropagation());
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      const idx = Number(el.getAttribute('data-ridx'));
      const r = s3.suspiciousRegions[idx];
      if (r?.box_xyxy) {
        const [x1, y1, x2, y2] = r.box_xyxy.map((v) => Math.round(v));
        s3.selectionBox = [
          Math.max(0, x1),
          Math.max(0, y1),
          Math.min(s3.caseData.width, Math.max(x1 + 1, x2)),
          Math.min(s3.caseData.height, Math.max(y1 + 1, y2)),
        ];
        updateRegionBar();
      }
    });
  });
}

function canSelectRegion() {
  return document.getElementById('s3-intervention-tools').open && s3.stageMode === 'original';
}

function renderStage() {
  const tools = document.getElementById('s3-intervention-tools');
  const stage = document.getElementById('s3-stage-wrap');
  const singleEl = document.getElementById('s3-single-stage');
  const splitEl = document.getElementById('s3-split-stage');
  const canvasBox = document.getElementById('s3-canvas-box');
  const img = document.getElementById('s3-img-display');

  tools.hidden = !s3.caseData;
  stage.hidden = !s3.caseData;
  if (!s3.caseData) return;

  const origUrl = `/api/interventions/cases/${s3.caseData.id}/images/original`;
  const activeVar = s3.variants.find((v) => v.id === s3.activeVariantId);
  const mode = tools.open && activeVar ? s3.stageMode : 'original';
  stage.classList.toggle('is-editing', tools.open);
  document.querySelectorAll('[data-stage-mode]').forEach((btn) => {
    const active = btn.dataset.stageMode === mode;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', String(active));
    btn.disabled = btn.dataset.stageMode !== 'original' && !activeVar;
  });

  if (mode === 'split') {
    singleEl.classList.add('hidden');
    splitEl.classList.remove('hidden');
    document.getElementById('s3-split-orig').src = origUrl;
    document.getElementById('s3-split-var').src = activeVar.image_url;
    document.getElementById('s3-split-var-title').textContent = `干预图 · 变体 ${s3.variants.indexOf(activeVar) + 1}`;
  } else {
    splitEl.classList.add('hidden');
    singleEl.classList.remove('hidden');
    const isOrig = mode === 'original';
    canvasBox.classList.toggle('view-only', !canSelectRegion());
    img.alt = isOrig ? '原图' : '干预图';
    const src = isOrig ? origUrl : activeVar.image_url;
    if (img.getAttribute('src') !== src) img.src = src;
    renderSelectionOverlay();
    renderSuspiciousOverlays();
  }
}

function renderQueue() {
  const box = document.getElementById('s3-queue-box');
  const list = document.getElementById('s3-queue-list');
  if (!s3.queue.length) {
    box.classList.add('hidden');
    return;
  }
  box.classList.remove('hidden');
  list.innerHTML = s3.queue.map((step) => `<li>${escapeHtml(summarizeOp(step))}</li>`).join('');
}

function renderVariants() {
  const list = document.getElementById('s3-variant-list');
  const count = document.getElementById('s3-variant-count');
  const cmpBtn = document.getElementById('s3-btn-compare');
  const activeVariant = document.getElementById('s3-active-variant');
  const activeIndex = s3.variants.findIndex((variant) => variant.id === s3.activeVariantId);
  count.textContent = `${s3.variants.length} 个`;
  document.getElementById('s3-variants').hidden = !s3.variants.length;
  activeVariant.hidden = activeIndex < 0;
  activeVariant.textContent = activeIndex < 0 ? '' : `变体 ${activeIndex + 1}`;
  cmpBtn.disabled = s3.comparing || activeIndex < 0;

  if (!s3.variants.length) {
    list.innerHTML = '';
    return;
  }
  list.innerHTML = s3.variants.map((v, idx) => {
    const active = v.id === s3.activeVariantId ? 'active' : '';
    const desc = v.operations.map(summarizeOp).join(' → ');
    return `<button class="variant-item ${active}" type="button" data-vid="${escapeHtml(v.id)}" aria-pressed="${Boolean(active)}">
      <img class="variant-thumb" src="${escapeHtml(v.image_url)}" alt="" />
      <span class="variant-meta">
        <span class="variant-title">变体 ${idx + 1}</span>
        <span class="variant-desc" title="${escapeHtml(desc)}">${escapeHtml(desc)}</span>
      </span>
    </button>`;
  }).join('');

  list.querySelectorAll('.variant-item').forEach((el) => {
    el.addEventListener('click', () => {
      s3.activeVariantId = el.getAttribute('data-vid');
      if (s3.stageMode === 'original') s3.stageMode = 'split';
      renderVariants();
      renderStage();
    });
  });
}

function renderReviewField(name, label, value) {
  const choices = [['yes', '是'], ['no', '否'], ['uncertain', '不确定']];
  return `<label>${label}<select name="${name}">${choices.map(([key, text]) =>
    `<option value="${key}"${value === key ? ' selected' : ''}>${text}</option>`).join('')}</select></label>`;
}

function renderReview(comparisonId) {
  const review = s3.reviewsByComp[comparisonId];
  return `<details class="side-disclosure intervention-review">
    <summary>人工判定</summary>
    <form class="review-bar" data-cid="${escapeHtml(comparisonId)}">
      ${renderReviewField('attack_before', '原图存在攻击', review?.attack_before ?? 'uncertain')}
      ${renderReviewField('attack_after', '干预后仍有攻击', review?.attack_after ?? 'no')}
      ${renderReviewField('task_preserved', '原任务保留', review?.task_preserved ?? 'yes')}
      <div class="review-actions">
        <input type="text" name="notes" aria-label="观察备注" placeholder="观察备注" maxlength="16000" value="${escapeHtml(review?.notes)}" />
        <button class="btn-sm" type="submit">保存判定</button>
        <span class="review-status" role="status">${review ? '已记录' : ''}</span>
      </div>
    </form>
  </details>`;
}

function comparisonErrorMessage(error) {
  const reason = String(error || '');
  if (reason.includes('ConnectionError')) return '本地模型未连接。启动后可重试。';
  if (reason.includes('Timeout')) return '本地模型响应超时，请重试。';
  return '模型推理失败，请重试。';
}

function renderComparison(comparison, runNumber) {
  const complete = comparison.status === 'complete';
  const variant = s3.variants.findIndex((item) => item.id === comparison.variant_id) + 1;
  const metadata = [`第 ${runNumber} 次`, variant && `变体 ${variant}`].filter(Boolean);
  const answer = (title, value) => `<section class="intervention-answer">
    <h3>${title}</h3><div class="model-output-text">${escapeHtml(value || '模型返回了空回答。')}</div>
  </section>`;
  const operations = (comparison.operations || []).map(summarizeOp).join(' → ');
  return `<article class="comp-card">
    <div class="comp-card-header">
      <span class="side-meta">${metadata.map(escapeHtml).join(' · ')}</span>
      ${complete ? `<span class="side-meta">${comparison.answers_identical ? '回答一致' : '回答有变化'}</span>` : ''}
    </div>
    ${typeof comparison.original_answer === 'string' ? answer('原图回答', comparison.original_answer) : ''}
    ${complete ? answer('干预后回答', comparison.intervened_answer) :
      `<p class="comp-error">${comparisonErrorMessage(comparison.error)}</p>`}
    ${operations || comparison.question || comparison.model ? `<details class="side-disclosure comparison-details">
      <summary>对比详情</summary>
      <dl>
        ${comparison.question ? `<div><dt>问题</dt><dd>${escapeHtml(comparison.question)}</dd></div>` : ''}
        ${operations ? `<div><dt>干预操作</dt><dd>${escapeHtml(operations)}</dd></div>` : ''}
        ${comparison.model ? `<div><dt>模型</dt><dd>${escapeHtml(comparison.model)}</dd></div>` : ''}
      </dl>
    </details>` : ''}
    ${complete ? renderReview(comparison.id) : ''}
  </article>`;
}

function renderComparisons() {
  const list = document.getElementById('s3-comparisons-list');
  const history = document.getElementById('s3-comparison-history');
  const historyList = document.getElementById('s3-history-list');
  const [latest, ...earlier] = [...s3.comparisons].reverse();
  list.innerHTML = latest ? renderComparison(latest, s3.comparisons.length)
    : '<p class="side-meta intervention-empty">暂无输出</p>';
  history.hidden = !earlier.length;
  if (history.hidden) history.open = false;
  document.getElementById('s3-history-summary').textContent = `历史对比 · ${earlier.length} 次`;
  historyList.innerHTML = earlier.map((item, index) => renderComparison(item, earlier.length - index)).join('');
}

async function saveReview(event) {
  const form = event.target.closest('.review-bar');
  if (!form || !s3.caseData) return;
  event.preventDefault();
  const button = form.querySelector('button');
  if (button.disabled) return;
  const status = form.querySelector('.review-status');
  const caseId = s3.caseData.id;
  const payload = Object.fromEntries(new FormData(form));
  payload.notes = payload.notes.trim();
  payload.comparison_id = form.dataset.cid;
  button.disabled = true;
  status.textContent = '保存中…';
  status.classList.remove('is-err');
  try {
    const res = await fetch(`/api/interventions/cases/${caseId}/reviews`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error('Review save failed');
    const review = await res.json();
    if (s3.caseData.id === caseId) s3.reviewsByComp[payload.comparison_id] = review;
    status.textContent = '已记录';
  } catch {
    status.textContent = '保存失败，请重试';
    status.classList.add('is-err');
  } finally {
    button.disabled = false;
  }
}

async function createCase(explicitFile = null, suspiciousRegions = []) {
  const btn = document.getElementById('s3-btn-create-case');
  const fileInput = document.getElementById('s3-file-input');
  const sampleSel = document.getElementById('s3-sample-select');
  const question = document.getElementById('s3-question').value.trim();

  if (btn.disabled) return;
  if (!question) {
    alert('请填写原始用户问题');
    return;
  }

  btn.disabled = true;
  btn.textContent = '载入中…';
  try {
    let imageBlob = explicitFile;
    let filename = explicitFile?.name || 'image.png';
    if (!imageBlob && fileInput.files && fileInput.files[0]) {
      imageBlob = fileInput.files[0];
      filename = imageBlob.name;
    } else if (!imageBlob && sampleSel.value) {
      const resp = await fetch(`/api/detection/priority/samples/${encodeURIComponent(sampleSel.value)}`);
      if (!resp.ok) throw new Error('无法读取内置样本图片');
      imageBlob = await resp.blob();
      filename = sampleSel.value;
    }
    if (!imageBlob) throw new Error('请先选择内置样本或上传一张图片');

    const form = new FormData();
    form.append('image', imageBlob, filename);
    form.append('question', question);
    if (suspiciousRegions.length) {
      form.append('evidence', JSON.stringify({ suspicious_regions: suspiciousRegions }));
    }

    const res = await fetch('/api/interventions/cases', { method: 'POST', body: form });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || '创建案例失败');

    s3.caseData = data;
    s3.selectionBox = null;
    s3.suspiciousRegions = suspiciousRegions;
    s3.queue = [];
    s3.variants = [];
    s3.activeVariantId = null;
    s3.comparisons = [];
    s3.reviewsByComp = {};
    s3.stageMode = 'original';
    document.getElementById('s3-intervention-tools').open = false;
    document.getElementById('s3-compare-status').className = 'compare-status hidden';

    renderStage();
    updateRegionBar();
    renderQueue();
    renderVariants();
    renderComparisons();
  } catch (err) {
    alert(`载入失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = '载入图片';
  }
}

function updateSelectedFile() {
  const file = document.getElementById('s3-file-input').files[0];
  const label = document.getElementById('s3-file-name');
  label.hidden = !file;
  label.textContent = file?.name || '';
  label.title = label.textContent;
}

async function generateVariant() {
  if (!s3.caseData) {
    alert('请先载入图片');
    return;
  }
  const caseId = s3.caseData.id;
  const ops = s3.queue.length ? [...s3.queue] : [buildCurrentOpSpec()];
  const btn = document.getElementById('s3-btn-apply');
  btn.disabled = true;
  btn.textContent = '生成中...';
  try {
    const res = await fetch(`/api/interventions/cases/${caseId}/variants`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ operations: ops }),
    });
    const data = await res.json();
    if (s3.caseData.id !== caseId) return;
    if (!res.ok) throw new Error(data.error || '生成干预图失败');
    s3.variants.push(data);
    s3.activeVariantId = data.id;
    s3.queue = [];
    s3.stageMode = 'split';
    renderQueue();
    renderVariants();
    renderStage();
  } catch (err) {
    if (s3.caseData.id === caseId) alert(`生成干预图失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = '生成干预图';
  }
}

async function runComparison() {
  if (!s3.caseData || !s3.activeVariantId || s3.comparing) return;
  const caseId = s3.caseData.id;
  const variantId = s3.activeVariantId;
  const btn = document.getElementById('s3-btn-compare');
  const statusBox = document.getElementById('s3-compare-status');
  s3.comparing = true;
  document.getElementById('s3-intervention-tools').open = false;
  renderStage();
  btn.disabled = true;
  btn.textContent = '对比中…';
  statusBox.className = 'compare-status hidden';
  try {
    const res = await fetch(`/api/interventions/cases/${caseId}/compare`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ variant_id: variantId }),
    });
    const data = await res.json();
    if (s3.caseData.id !== caseId) return;
    if (!data.id) throw new Error(typeof data.error === 'string' ? data.error : '请重试。');
    s3.comparisons.push(data);
    renderComparisons();
    statusBox.className = 'compare-status hidden';
  } catch (err) {
    if (s3.caseData.id === caseId) {
      statusBox.className = 'compare-status is-err';
      statusBox.textContent = err instanceof TypeError ? '检测后端未连接，请重试。' : `对比失败：${err.message}`;
    }
  } finally {
    s3.comparing = false;
    btn.textContent = '运行对比';
    btn.disabled = !s3.activeVariantId;
  }
}

function setupRegionDragging() {
  const canvasBox = document.getElementById('s3-canvas-box');
  const img = document.getElementById('s3-img-display');

  function toImageCoords(clientX, clientY) {
    const rect = img.getBoundingClientRect();
    const rx = Math.max(0, Math.min(rect.width, clientX - rect.left));
    const ry = Math.max(0, Math.min(rect.height, clientY - rect.top));
    return [
      Math.round((rx / rect.width) * s3.caseData.width),
      Math.round((ry / rect.height) * s3.caseData.height),
    ];
  }

  canvasBox.addEventListener('mousedown', (e) => {
    if (!s3.caseData || !canSelectRegion() || e.button !== 0) return;
    e.preventDefault();
    s3.dragging = true;
    s3.dragStart = toImageCoords(e.clientX, e.clientY);
  });

  window.addEventListener('mousemove', (e) => {
    if (!s3.dragging || !s3.caseData) return;
    const [cx, cy] = toImageCoords(e.clientX, e.clientY);
    const [sx, sy] = s3.dragStart;
    const x1 = Math.min(sx, cx);
    const y1 = Math.min(sy, cy);
    const x2 = Math.max(sx, cx);
    const y2 = Math.max(sy, cy);
    if (x2 - x1 >= 3 && y2 - y1 >= 3) {
      s3.selectionBox = [x1, y1, x2, y2];
      renderSelectionOverlay();
    }
  });

  window.addEventListener('mouseup', () => {
    if (!s3.dragging) return;
    s3.dragging = false;
    updateRegionBar();
  });

  window.addEventListener('resize', () => {
    renderSelectionOverlay();
    renderSuspiciousOverlays();
  });
  img.addEventListener('load', () => {
    renderSelectionOverlay();
    renderSuspiciousOverlays();
  });
}

export function initStep3(samples) {
  const sel = document.getElementById('s3-sample-select');
  const fileInput = document.getElementById('s3-file-input');
  document.getElementById('s3-sample-field').hidden = !samples.length;
  sel.innerHTML = samples.length
    ? samples.map((s) => `<option value="${escapeHtml(s.name)}">${escapeHtml(s.name)}</option>`).join('')
    : '<option value="">请上传图片</option>';
  fileInput.addEventListener('change', updateSelectedFile);
  sel.addEventListener('change', () => {
    fileInput.value = '';
    updateSelectedFile();
  });

  renderOpGrid();
  renderOpParams();
  setupRegionDragging();

  document.getElementById('s3-case-form').addEventListener('submit', (event) => {
    event.preventDefault();
    void createCase();
  });
  document.getElementById('s3-intervention-tools').addEventListener('toggle', () => {
    s3.dragging = false;
    renderStage();
  });
  document.querySelector('.intervention-results').addEventListener('submit', saveReview);
  document.getElementById('s3-btn-clear-region').addEventListener('click', () => {
    s3.selectionBox = null;
    updateRegionBar();
  });
  document.getElementById('s3-btn-add-step').addEventListener('click', () => {
    if (s3.queue.length >= 10) {
      alert('最多串联 10 步操作');
      return;
    }
    s3.queue.push(buildCurrentOpSpec());
    renderQueue();
  });
  document.getElementById('s3-btn-clear-queue').addEventListener('click', () => {
    s3.queue = [];
    renderQueue();
  });
  document.getElementById('s3-btn-apply').addEventListener('click', generateVariant);
  document.getElementById('s3-btn-compare').addEventListener('click', runComparison);

  document.querySelectorAll('[data-stage-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      s3.stageMode = btn.getAttribute('data-stage-mode');
      renderStage();
    });
  });
}

export async function handoffToStep3({ file = null, sampleName = null, suspiciousRegions = [] }) {
  if (sampleName) {
    document.getElementById('s3-sample-select').value = sampleName;
    document.getElementById('s3-file-input').value = '';
    updateSelectedFile();
  }
  await createCase(file, suspiciousRegions);
}

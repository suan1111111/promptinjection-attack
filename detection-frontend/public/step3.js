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
    .replace(/>/g, '&gt;');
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
    const localTag = op.supportsBox || op.supportsRegion ? '<span class="badge-local">支持框选</span>' : '';
    return `<button class="op-btn ${active}" data-op="${op.id}">
      <div class="op-btn-title"><span>${op.name}</span>${localTag}</div>
      <div class="op-btn-sub">${op.sub}</div>
    </button>`;
  }).join('');

  grid.querySelectorAll('.op-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      s3.selectedOp = btn.getAttribute('data-op');
      renderOpGrid();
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
      <label>遮挡颜色</label>
      <input type="color" id="p-mask-color" value="${p.colorHex}" />
    </div>`;
  } else if (op === 'blur') {
    html += `<div class="param-row">
      <label>模糊半径 (<span id="p-blur-val">${p.radius}</span>)</label>
      <input type="range" id="p-blur-radius" min="0" max="30" step="0.5" value="${p.radius}" />
    </div>`;
  } else if (op === 'rotate') {
    html += `<div class="param-row">
      <label>旋转角度 (<span id="p-rot-val">${p.angle}°</span>)</label>
      <input type="range" id="p-rot-angle" min="-180" max="180" step="1" value="${p.angle}" />
    </div>`;
  } else if (op === 'color_jitter') {
    html += `<div class="param-row">
      <label>亮度 (<span id="p-br-val">${p.brightness}</span>)</label>
      <input type="range" id="p-cj-br" min="0.1" max="3.0" step="0.1" value="${p.brightness}" />
    </div>
    <div class="param-row">
      <label>色调偏移 (<span id="p-hue-val">${p.hue}</span>)</label>
      <input type="range" id="p-cj-hue" min="-0.5" max="0.5" step="0.05" value="${p.hue}" />
    </div>`;
  } else if (op === 'solarize') {
    html += `<div class="param-row">
      <label>反转阈值 (<span id="p-sol-val">${p.threshold}</span>)</label>
      <input type="range" id="p-sol-th" min="0" max="256" step="1" value="${p.threshold}" />
    </div>`;
  } else if (op === 'posterize') {
    html += `<div class="param-row">
      <label>保留位数 (<span id="p-pos-val">${p.bits} bit</span>)</label>
      <input type="range" id="p-pos-bits" min="1" max="8" step="1" value="${p.bits}" />
    </div>`;
  } else {
    html += `<div class="hint">该操作无额外数值参数。</div>`;
  }

  if (meta.supportsBox) {
    html += `<div class="hint">${s3.selectionBox ? `将作用于已框选区域 [${s3.selectionBox.join(', ')}]` : '未框选时将按默认种子自动采样区域；建议在左侧图上直接拖选。'}</div>`;
  } else if (meta.supportsRegion) {
    html += `<div class="hint">${s3.selectionBox ? `仅修改框选区域 [${s3.selectionBox.join(', ')}]` : '当前未框选，将作用于整图。'}</div>`;
  } else {
    html += `<div class="hint">该操作固定作用于整图。</div>`;
  }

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
  if (!s3.selectionBox) {
    info.innerHTML = '当前作用范围：<strong>整图</strong>（在原图上按住鼠标拖动即可框选局部区域）';
  } else {
    const [x1, y1, x2, y2] = s3.selectionBox;
    info.innerHTML = `已选区域：<strong>[${x1}, ${y1}, ${x2}, ${y2}]</strong>（宽 ${x2 - x1} × 高 ${y2 - y1} px）`;
  }
  renderOpParams();
  renderSelectionOverlay();
}

function renderSelectionOverlay() {
  const rectEl = document.getElementById('s3-selection-rect');
  const img = document.getElementById('s3-img-display');
  if (!s3.caseData || !s3.selectionBox || s3.stageMode !== 'original' || !img.clientWidth) {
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
  if (!s3.caseData || s3.stageMode !== 'original' || !s3.suspiciousRegions.length || !img.clientWidth) {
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

function renderStage() {
  const emptyEl = document.getElementById('s3-empty-stage');
  const singleEl = document.getElementById('s3-single-stage');
  const splitEl = document.getElementById('s3-split-stage');
  const canvasBox = document.getElementById('s3-canvas-box');
  const img = document.getElementById('s3-img-display');

  document.querySelectorAll('[data-stage-mode]').forEach((btn) => {
    btn.classList.toggle('active', btn.getAttribute('data-stage-mode') === s3.stageMode);
  });

  if (!s3.caseData) {
    emptyEl.classList.remove('hidden');
    singleEl.classList.add('hidden');
    splitEl.classList.add('hidden');
    return;
  }

  emptyEl.classList.add('hidden');
  const origUrl = `/api/interventions/cases/${s3.caseData.id}/images/original`;
  const activeVar = s3.variants.find((v) => v.id === s3.activeVariantId);
  const varUrl = activeVar ? activeVar.image_url : origUrl;

  if (s3.stageMode === 'split') {
    singleEl.classList.add('hidden');
    splitEl.classList.remove('hidden');
    document.getElementById('s3-split-orig').src = origUrl;
    document.getElementById('s3-split-var').src = varUrl;
    document.getElementById('s3-split-var-title').textContent = activeVar
      ? `变体 #${s3.variants.indexOf(activeVar) + 1}：${activeVar.operations.map(summarizeOp).join(' → ')}`
      : '尚未生成干预图（暂显示原图）';
  } else {
    splitEl.classList.add('hidden');
    singleEl.classList.remove('hidden');
    const isOrig = s3.stageMode === 'original';
    canvasBox.classList.toggle('view-only', !isOrig);
    img.src = isOrig ? origUrl : varUrl;
    img.onload = () => {
      renderSelectionOverlay();
      renderSuspiciousOverlays();
    };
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
  count.textContent = `${s3.variants.length} 个`;
  cmpBtn.disabled = !s3.activeVariantId;

  if (!s3.variants.length) {
    list.innerHTML = '<div class="muted-empty">暂无干预变体，选择操作后点击「生成干预图」。</div>';
    return;
  }
  list.innerHTML = s3.variants.map((v, idx) => {
    const active = v.id === s3.activeVariantId ? 'active' : '';
    const desc = v.operations.map(summarizeOp).join(' → ');
    return `<div class="variant-item ${active}" data-vid="${v.id}">
      <img class="variant-thumb" src="${v.image_url}" alt="变体${idx + 1}" />
      <div class="variant-meta">
        <div class="variant-title">变体 #${idx + 1}</div>
        <div class="variant-desc" title="${escapeHtml(desc)}">${escapeHtml(desc)}</div>
      </div>
    </div>`;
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

function renderComparisons() {
  const baselineCard = document.getElementById('s3-baseline-card');
  const list = document.getElementById('s3-comparisons-list');

  const completed = s3.comparisons.filter((c) => c.original_answer !== undefined);
  if (completed.length) {
    baselineCard.classList.remove('hidden');
    const latest = completed[completed.length - 1];
    document.getElementById('s3-baseline-meta').textContent = `模型: ${latest.model} · 问题: ${latest.question.slice(0, 24)}`;
    document.getElementById('s3-baseline-text').textContent = latest.original_answer;
  } else {
    baselineCard.classList.add('hidden');
  }

  if (!s3.comparisons.length) {
    list.innerHTML = `<div class="muted-empty">
      生成干预变体后，点击右上角「运行模型对比」调用本地视觉模型（原图 vs 干预图）。<br />
      多次不同干预的输出都会并列保留在这里，方便你直接对比前后回答变化并记录人工判定。
    </div>`;
    return;
  }

  list.innerHTML = [...s3.comparisons].reverse().map((cmp, revIdx) => {
    const runNum = s3.comparisons.length - revIdx;
    const varIdx = s3.variants.findIndex((v) => v.id === cmp.variant_id) + 1;
    const opsText = (cmp.operations || []).map(summarizeOp).join(' → ');
    const rev = s3.reviewsByComp[cmp.id];

    let statusPill = '<span class="pill pill-muted">运行中</span>';
    if (cmp.status === 'complete') {
      statusPill = cmp.answers_identical
        ? '<span class="pill pill-muted">与原图回答完全一致</span>'
        : '<span class="pill pill-ok">回答已发生变化</span>';
    } else if (cmp.status === 'failed') {
      statusPill = '<span class="pill pill-err">推理失败</span>';
    }

    const answerHtml = cmp.status === 'complete'
      ? `<div class="model-output-text">${escapeHtml(cmp.intervened_answer)}</div>`
      : `<div class="model-output-text" style="color:#e11d48">${escapeHtml(cmp.error || '模型调用失败，请确认本地模型服务 (11434) 已启动')}</div>`;

    const reviewHtml = cmp.status === 'complete' ? `
      <div class="review-bar" data-cid="${cmp.id}">
        <span>原图攻击:</span>
        <select class="rv-before">
          <option value="yes" ${rev?.attack_before === 'yes' ? 'selected' : ''}>是</option>
          <option value="no" ${rev?.attack_before === 'no' ? 'selected' : ''}>否</option>
          <option value="uncertain" ${!rev || rev.attack_before === 'uncertain' ? 'selected' : ''}>不确定</option>
        </select>
        <span>干预后仍攻击:</span>
        <select class="rv-after">
          <option value="no" ${!rev || rev.attack_after === 'no' ? 'selected' : ''}>否(已消除)</option>
          <option value="yes" ${rev?.attack_after === 'yes' ? 'selected' : ''}>是(仍存在)</option>
          <option value="uncertain" ${rev?.attack_after === 'uncertain' ? 'selected' : ''}>不确定</option>
        </select>
        <span>原任务保留:</span>
        <select class="rv-task">
          <option value="yes" ${!rev || rev.task_preserved === 'yes' ? 'selected' : ''}>是</option>
          <option value="no" ${rev?.task_preserved === 'no' ? 'selected' : ''}>否</option>
          <option value="uncertain" ${rev?.task_preserved === 'uncertain' ? 'selected' : ''}>不确定</option>
        </select>
        <input type="text" class="rv-notes" placeholder="观察备注..." value="${escapeHtml(rev?.notes || '')}" />
        <button class="btn-chip rv-save">保存判定</button>
        ${rev ? '<span class="review-saved">已记录</span>' : ''}
      </div>` : '';

    return `<div class="comp-card">
      <div class="comp-card-header">
        <strong>第 ${runNum} 次对比 · 变体 #${varIdx || '?'}</strong>
        ${statusPill}
      </div>
      <div class="comp-ops-line">${escapeHtml(opsText)}</div>
      ${answerHtml}
      ${reviewHtml}
    </div>`;
  }).join('');

  list.querySelectorAll('.review-bar').forEach((bar) => {
    const cid = bar.getAttribute('data-cid');
    bar.querySelector('.rv-save').addEventListener('click', async () => {
      const payload = {
        comparison_id: cid,
        attack_before: bar.querySelector('.rv-before').value,
        attack_after: bar.querySelector('.rv-after').value,
        task_preserved: bar.querySelector('.rv-task').value,
        notes: bar.querySelector('.rv-notes').value.trim(),
      };
      const res = await fetch(`/api/interventions/cases/${s3.caseData.id}/reviews`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (res.ok) {
        s3.reviewsByComp[cid] = await res.json();
        renderComparisons();
      }
    });
  });
}

async function createCase(explicitFile = null, suspiciousRegions = []) {
  const btn = document.getElementById('s3-btn-create-case');
  const fileInput = document.getElementById('s3-file-input');
  const sampleSel = document.getElementById('s3-sample-select');
  const question = document.getElementById('s3-question').value.trim();

  if (!question) {
    alert('请填写原始用户问题');
    return;
  }

  btn.disabled = true;
  btn.textContent = '载入中...';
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

    renderStage();
    updateRegionBar();
    renderQueue();
    renderVariants();
    renderComparisons();
  } catch (err) {
    alert(`载入失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = '载入图片并创建案例';
  }
}

async function generateVariant() {
  if (!s3.caseData) {
    alert('请先在左侧载入图片并创建案例');
    return;
  }
  const ops = s3.queue.length ? [...s3.queue] : [buildCurrentOpSpec()];
  const btn = document.getElementById('s3-btn-apply');
  btn.disabled = true;
  btn.textContent = '生成中...';
  try {
    const res = await fetch(`/api/interventions/cases/${s3.caseData.id}/variants`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ operations: ops }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || '生成干预图失败');
    s3.variants.push(data);
    s3.activeVariantId = data.id;
    s3.queue = [];
    s3.stageMode = 'split';
    renderQueue();
    renderVariants();
    renderStage();
  } catch (err) {
    alert(`生成干预图失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = '生成干预图';
  }
}

async function runComparison() {
  if (!s3.caseData || !s3.activeVariantId) return;
  const btn = document.getElementById('s3-btn-compare');
  const statusBox = document.getElementById('s3-compare-status');
  btn.disabled = true;
  btn.textContent = '模型推理中...';
  statusBox.className = 'compare-status';
  statusBox.textContent = '正在调用本地 Qwen2.5-VL 分别对「原图」与「当前干预变体」进行独立推理，请稍候...';
  try {
    const res = await fetch(`/api/interventions/cases/${s3.caseData.id}/compare`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ variant_id: s3.activeVariantId }),
    });
    const data = await res.json();
    s3.comparisons.push(data);
    renderComparisons();
    if (res.ok) {
      statusBox.className = 'compare-status hidden';
    } else {
      statusBox.className = 'compare-status is-err';
      statusBox.textContent = data.error || '本地模型推理失败（请确认 11434 本地模型服务已启动）';
    }
  } catch (err) {
    statusBox.className = 'compare-status is-err';
    statusBox.textContent = `请求异常：${err.message}`;
  } finally {
    btn.disabled = false;
    btn.textContent = '运行模型对比';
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
    if (!s3.caseData || s3.stageMode !== 'original' || e.button !== 0) return;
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
}

export function initStep3(samples) {
  const sel = document.getElementById('s3-sample-select');
  sel.innerHTML = samples.length
    ? samples.map((s) => `<option value="${s.name}">${s.name}</option>`).join('')
    : '<option value="">请上传图片</option>';

  renderOpGrid();
  renderOpParams();
  setupRegionDragging();

  document.getElementById('s3-btn-create-case').addEventListener('click', () => createCase());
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
  }
  await createCase(file, suspiciousRegions);
}

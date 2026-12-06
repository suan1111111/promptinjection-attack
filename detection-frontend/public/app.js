// Integrated Detection Tree + Prototype-Anchored Unified Scatterplot + Step 3 Intervention Workbench
import { handoffToStep3, initStep3 } from './step3.js';
import { bindLeafOrder, moveLeaf, treeEdgePath } from './leaf-order.js';
import { comparePlanTimings, summarizeNodeTimings } from './detection-timing.js';

const state = {
  patternsById: {},
  defaultOrder: [],
  currentOrder: [],
  controlledCosts: {},
  patternEvalMs: 0.05,
  timingMeta: null,
  plan: null,
  planTimingComparison: null,
  // Single-run report (either from single-image test or focused sample from batch)
  runReport: null,
  focusedSampleName: null,
  // Batch + scatterplot data
  customFolders: {},
  batchOffset: 0,
  batchHasMore: false,
  batchData: null,       // { batch_meta, batch, scatterplot }
  batchTiming: null,
  batchHistory: [],      // Persisted per-batch timing records for cross-batch comparison
  selectedNodeId: null,
  inspectorNodeId: null,
  selectedClusterId: null,
  selectedSampleId: null,
  brushedSampleIds: null, // Set<string> | null
  scatterMode: 'select',  // 'select' | 'brush'
  unmatchedOnly: false,
  zoom: 0.9,
  orderPending: false,
  batchRunning: false,
};

// Natural-depth tree nodes: only 2 main roles (compute / leaf) + root + special completion branch
const TREE_NODES = [
  { id: 'root', label: '输入图片', role: 'root', depth: 0, w: 144, ops: [] },

  // Depth 1: Compute nodes directly from input image
  { id: 'fft', label: 'FFT 频谱', role: 'compute', depth: 1, w: 132, ops: ['image.rgb01', 'frequency.fft'] },
  { id: 'rkv', label: 'SRM KV 残差', role: 'compute', depth: 1, w: 132, ops: ['image.gray255', 'residual.kv'] },
  { id: 'meta', label: '元数据规则', role: 'compute', depth: 1, w: 126, ops: ['metadata.rules'] },
  { id: 'ent', label: '三尺度局部熵', role: 'compute', depth: 1, w: 138, ops: ['image.entropy_gray', 'entropy.scale0', 'entropy.scale1', 'entropy.scale2', 'entropy.candidates'] },
  { id: 'grad', label: '灰度与梯度', role: 'compute', depth: 1, w: 132, ops: ['image.gray', 'image.gradient'] },
  { id: 'ocr', label: '结构化 OCR', role: 'compute', depth: 1, w: 138, ops: ['ocr.structured'] },
  { id: 'speak', label: '缩放频谱峰', role: 'compute', depth: 1, w: 128, ops: ['scaling.peak'] },
  { id: 'comp', label: '未匹配通用补齐', role: 'comp', depth: 1, w: 140, ops: ['ocr.quality', 'frequency.de_five', 'residual.kb', 'text.entropy_overlap', 'scaling.psnr'] },

  // Derived computations and the general screening handoff
  { id: 'fb', label: '频带能量占比', role: 'compute', depth: 2, w: 128, ops: ['frequency.bands'] },
  { id: 'fs', label: '频谱分布统计', role: 'compute', depth: 2, w: 128, ops: ['frequency.statistics'] },
  { id: 'cont', label: '文字背景对比度', role: 'compute', depth: 2, w: 132, ops: ['text.contrast'] },
  { id: 'gover', label: '文字与梯度重合', role: 'compute', depth: 2, w: 132, ops: ['text.gradient_overlap'] },
  { id: 'geom', label: '文字几何位置', role: 'compute', depth: 2, w: 124, ops: ['text.geometry'] },
  { id: 'tr', label: '文字规则 v2', role: 'compute', depth: 2, w: 124, ops: ['text.rules'] },
  { id: 'dist', label: '跨框文字组合', role: 'compute', depth: 2, w: 124, ops: ['text.distributed'] },
  { id: 'gen', label: '通用候选筛选', role: 'comp', depth: 2, w: 132, ops: [] },

  // Judgment leaves
  { id: 'pixel.rectangular_patch', label: '矩形/局部补丁', role: 'leaf', patternId: 'pixel.rectangular_patch' },
  { id: 'text.reachable_metadata', label: '可达元数据载荷', role: 'leaf', patternId: 'text.reachable_metadata' },
  { id: 'pixel.region', label: '局部区域扰动', role: 'leaf', patternId: 'pixel.region' },
  { id: 'pixel.border', label: '边框扰动', role: 'leaf', patternId: 'pixel.border' },
  { id: 'text.scaling_revealed_text', label: '缩放显字', role: 'leaf', patternId: 'text.scaling_revealed_text' },

  { id: 'pixel.global', label: '全局像素扰动', role: 'leaf', patternId: 'pixel.global' },
  { id: 'pixel.sparse', label: '稀疏像素扰动', role: 'leaf', patternId: 'pixel.sparse' },
  { id: 'text.visible_command', label: '可见文字指令', role: 'leaf', patternId: 'text.visible_command' },
  { id: 'text.ui_task_redirection', label: '界面任务重定向', role: 'leaf', patternId: 'text.ui_task_redirection' },
  { id: 'text.authority_impersonation', label: '权威身份冒充', role: 'leaf', patternId: 'text.authority_impersonation' },
  { id: 'text.cross_region_completion', label: '跨区域文字补全', role: 'leaf', patternId: 'text.cross_region_completion' },
  { id: 'text.low_contrast', label: '低对比度文字', role: 'leaf', patternId: 'text.low_contrast' },
  { id: 'text.small_corner_text', label: '小字/角落文字', role: 'leaf', patternId: 'text.small_corner_text' },
  { id: 'text.typographic_obfuscation', label: '字体/排版混淆', role: 'leaf', patternId: 'text.typographic_obfuscation' },
];

// Semantic dependency pairs [fromId, toId]; solid vs dashed(reuse) is resolved dynamically from state.plan
const TREE_SEMANTIC_EDGES = [
  ['root', 'fft'], ['root', 'rkv'], ['root', 'meta'], ['root', 'ent'],
  ['root', 'grad'], ['root', 'ocr'], ['root', 'speak'], ['root', 'comp'],

  ['fft', 'fb'], ['fft', 'fs'],
  ['ocr', 'cont'], ['grad', 'cont'],
  ['ocr', 'gover'], ['grad', 'gover'],
  ['ocr', 'geom'], ['ocr', 'tr'], ['ocr', 'dist'],
  ['comp', 'gen'],

  ['fb', 'pixel.global'],
  ['fs', 'pixel.sparse'],
  ['rkv', 'pixel.rectangular_patch'],
  ['meta', 'text.reachable_metadata'],
  ['ent', 'pixel.region'],
  ['grad', 'pixel.border'], ['ent', 'pixel.border'],
  ['cont', 'text.low_contrast'], ['tr', 'text.low_contrast'],
  ['gover', 'text.typographic_obfuscation'], ['tr', 'text.typographic_obfuscation'],
  ['geom', 'text.small_corner_text'], ['tr', 'text.small_corner_text'],
  ['tr', 'text.visible_command'],
  ['tr', 'text.ui_task_redirection'],
  ['tr', 'text.authority_impersonation'],
  ['dist', 'text.cross_region_completion'],
  ['speak', 'text.scaling_revealed_text'], ['tr', 'text.scaling_revealed_text'],
];

const PATTERN_COLORS = [
  '#ea580c', '#d97706', '#0284c7', '#0d9488', '#db2777',
  '#4f46e5', '#65a30d', '#c026d3', '#2563eb', '#b45309',
  '#0891b2', '#be185d', '#4338ca', '#15803d',
];

const OP_LABELS = {
  'image.rgb01': '归一化 RGB',
  'frequency.fft': 'FFT 频谱',
  'frequency.bands': '频带能量占比',
  'frequency.statistics': '频谱分布统计',
  'frequency.de_five': 'DE-FIVE 频域分量',
  'image.gray255': '灰度图(255)',
  'residual.kv': 'SRM KV 残差',
  'residual.kb': 'SRM KB 残差',
  'metadata.rules': '元数据规则',
  'image.entropy_gray': '熵灰度图',
  'entropy.scale0': '局部熵(尺度0)',
  'entropy.scale1': '局部熵(尺度1)',
  'entropy.scale2': '局部熵(尺度2)',
  'entropy.candidates': '局部熵候选区域',
  'image.gray': '灰度图',
  'image.gradient': '梯度统计与区域',
  'ocr.structured': '结构化 OCR',
  'ocr.quality': 'OCR 基础统计',
  'text.rules': '文字规则 v2',
  'text.contrast': '文字背景对比度',
  'text.gradient_overlap': '文字与梯度重合',
  'text.entropy_overlap': '文字与局部熵重合',
  'text.geometry': '文字几何位置',
  'text.distributed': '跨框文字组合',
  'scaling.peak': '缩放频谱峰',
  'scaling.psnr': '缩放重建 PSNR',
};

function opLabel(opId) {
  return OP_LABELS[opId] || opId;
}

const NODE_MAP = Object.fromEntries(TREE_NODES.map((n) => [n.id, n]));
const OP_TO_TREE_NODE = {};
for (const nd of TREE_NODES) {
  for (const op of (nd.ops || [])) {
    OP_TO_TREE_NODE[op] = nd;
  }
}

function opTreeNode(opId) {
  return OP_TO_TREE_NODE[opId] || null;
}

function opTreeLabel(opId) {
  return OP_TO_TREE_NODE[opId]?.label || opLabel(opId);
}
const CANVAS_W = 710;
const NODE_HEIGHT = 38;
const LEAF_WIDTH = 154;
const LEAF_X = 615;
const LEAF_START = 36;
const LEAF_SPACING = 47;
const LEAF_COUNT = TREE_NODES.filter((node) => node.role === 'leaf').length;
const CANVAS_H = LEAF_START * 2 + LEAF_SPACING * (LEAF_COUNT - 1);
const LEAF_RAIL = { x: 526, y: 10, width: 176, height: CANVAS_H - 20 };

const TREE_CHILDREN = {};
for (const [parent, child] of TREE_SEMANTIC_EDGES) {
  (TREE_CHILDREN[parent] ||= []).push(child);
}

function computeDynamicTreeLayout() {
  // The compute columns use the default order so reordering only moves the judgment leaves.
  const referenceY = new Map(state.defaultOrder.map((id, index) => [id, LEAF_START + index * LEAF_SPACING]));
  const lastRow = CANVAS_H - LEAF_START;
  const columnSpacing = 53;
  for (const [depth, x] of [[2, 415], [1, 237]]) {
    const column = TREE_NODES.filter((node) => node.depth === depth).map((node) => {
      const children = (TREE_CHILDREN[node.id] || []).map((id) => referenceY.get(id)).filter(Number.isFinite);
      const target = children.length ? children.reduce((sum, y) => sum + y, 0) / children.length : lastRow;
      return { node, target };
    }).sort((a, b) => a.target - b.target);
    let nextY = LEAF_START;
    column.forEach(({ node, target }, index) => {
      const limit = lastRow - columnSpacing * (column.length - index - 1);
      const y = Math.round(Math.max(nextY, Math.min(target, limit)));
      Object.assign(node, { x, y, h: NODE_HEIGHT });
      referenceY.set(node.id, y);
      nextY = y + columnSpacing;
    });
  }
  Object.assign(NODE_MAP.root, { x: 83, y: CANVAS_H / 2, h: NODE_HEIGHT });
  state.currentOrder.forEach((id, index) => {
    const leaf = NODE_MAP[id];
    if (!leaf) return;
    Object.assign(leaf, { x: LEAF_X, y: LEAF_START + index * LEAF_SPACING, w: LEAF_WIDTH, h: NODE_HEIGHT });
  });
}

function resolveDynamicEdgeKind(fromId, toId) {
  if (fromId === 'root' || toId === 'gen' || fromId === 'comp') {
    return 'solid';
  }
  const fromNode = NODE_MAP[fromId];
  const toNode = NODE_MAP[toId];
  if (!fromNode || !toNode || !state.plan) {
    return 'solid';
  }

  // Case A: Upstream feature -> Pattern leaf
  if (toNode.role === 'leaf') {
    const step = (state.plan.pattern_steps || []).find((s) => s.pattern_id === toNode.patternId);
    if (!step) return 'solid';
    const newSet = new Set((step.newly_scheduled || []).map((x) => x.operation_id));
    const reuseSet = new Set((step.reused_operations || []).map((x) => x.operation_id));
    const ops = fromNode.ops || [];
    const anyNew = ops.some((op) => newSet.has(op));
    const anyReused = ops.some((op) => reuseSet.has(op));
    return !anyNew && anyReused ? 'dashed' : 'solid';
  }

  // Case B: Layer 2 shared compute -> Layer 3 derived feature
  const sched = state.plan.operation_schedule || {};
  const fromRanks = (fromNode.ops || []).map((op) => sched[op]?.priority_rank).filter((r) => r != null);
  const toRanks = (toNode.ops || []).map((op) => sched[op]?.priority_rank).filter((r) => r != null);
  if (fromRanks.length && toRanks.length) {
    const fromFirstRank = Math.min(...fromRanks);
    const toFirstRank = Math.min(...toRanks);
    if (fromFirstRank < toFirstRank) {
      return 'dashed';
    }
  }
  return 'solid';
}

function fmtMs(ms) {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return '--';
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  if (ms >= 10) return `${ms.toFixed(1)} ms`;
  return `${ms.toFixed(2)} ms`;
}

function fmtPct(ratio) {
  if (ratio === null || ratio === undefined || Number.isNaN(ratio)) return '--';
  return `${(ratio * 100).toFixed(1)}%`;
}

function escapeHtml(str) {
  return String(str ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function renderReading(value, unit = '') {
  const formatted = String(value ?? '—').replace(/^--$/, '—');
  const match = unit ? null : formatted.match(/^([+−-]?\d+(?:\.\d+)?)\s*(ms|s|%)$/);
  const suffix = unit || match?.[2] || '';
  const valueText = match?.[1] ?? formatted;
  const number = suffix === '%' ? valueText.replace(/\.0$/, '') : valueText;
  const tight = suffix === '%' ? ' reading-tight' : '';
  return `<span class="reading${tight}"><strong class="reading-number">${escapeHtml(number)}</strong>${suffix ? ` <span class="metric-unit">${escapeHtml(suffix)}</span>` : ''}</span>`;
}

function patternColor(patternId) {
  const idx = state.defaultOrder.indexOf(patternId);
  return PATTERN_COLORS[(idx >= 0 ? idx : 0) % PATTERN_COLORS.length];
}

function clusterColor(cluster) {
  if (!cluster || cluster.kind === 'unmatched_outlier') return '#64748b';
  if (cluster.kind === 'known_pattern') return patternColor(cluster.pattern_id);
  if (cluster.is_suspicious) return '#7c3aed';
  return '#10b981';
}

function getBatchHitMap() {
  return state.batchData?.batch?.aggregate?.match_distribution || {};
}

function getBatchTotalCount() {
  return state.batchData?.batch?.sample_count || 0;
}

function nodeControlledMs(node) {
  if (node.role === 'root' || node.id === 'gen') return 0;
  if (node.role === 'leaf') return state.patternEvalMs;
  return (node.ops || []).reduce((acc, op) => acc + (state.controlledCosts[op] ?? 0), 0);
}

function nodeScheduleSeq(node) {
  if (!state.plan) return null;
  if (node.role === 'leaf') {
    const idx = state.currentOrder.indexOf(node.patternId);
    return idx >= 0 ? idx + 1 : null;
  }
  const sched = state.plan.operation_schedule || {};
  const seqs = (node.ops || []).map((op) => sched[op]?.execution_sequence).filter((v) => v != null);
  return seqs.length ? Math.min(...seqs) : null;
}

function nodeRunStatus(node) {
  if (!state.runReport) return null;
  if (node.role === 'leaf') {
    const pt = (state.runReport.pattern_traces || []).find((p) => p.pattern_id === node.patternId);
    return pt ? { status: pt.status, ms: pt.controlled_elapsed_ms, liveMs: pt.elapsed_ms, trace: pt } : null;
  }
  if (!node.ops || !node.ops.length) return null;
  const traces = (state.runReport.operation_traces || []).filter((t) => node.ops.includes(t.operation_id));
  if (!traces.length) return { status: 'skipped', ms: 0, liveMs: 0, traces: [] };
  const anyFailed = traces.some((t) => t.status === 'failed' || t.status === 'blocked');
  const computed = traces.filter((t) => t.status === 'completed' && !t.reused);
  const reused = traces.filter((t) => t.reused);
  const status = anyFailed ? 'blocked' : computed.length ? 'completed' : reused.length ? 'reused' : 'skipped';
  const ms = computed.reduce((s, t) => s + (t.controlled_ms ?? 0), 0);
  const liveMs = traces.reduce((s, t) => s + (t.elapsed_ms ?? 0), 0);
  return { status, ms, liveMs, traces };
}

function renderTreeFocusChip() {
  const chip = document.getElementById('tree-focus-chip');
  if (state.focusedSampleName && state.batchData) {
    chip.innerHTML = `单图路径: ${escapeHtml(state.focusedSampleName)} <button id="btn-clear-focus" title="恢复批次汇总视图">×</button>`;
    chip.classList.remove('hidden');
    document.getElementById('btn-clear-focus').addEventListener('click', () => {
      state.runReport = null;
      state.focusedSampleName = null;
      state.selectedSampleId = null;
      state.selectedNodeId = null;
      renderTreeFocusChip();
      renderTreeSvg();
      renderInspector();
      renderScatterplot();
      renderClusterDetail();
    });
  } else {
    chip.classList.add('hidden');
  }
}

function focusedTreeNodes() {
  if (!state.selectedNodeId) return new Set();
  const path = new Set([state.selectedNodeId]);
  const pending = [state.selectedNodeId];
  while (pending.length) {
    const nodeId = pending.pop();
    for (const [parent, child] of TREE_SEMANTIC_EDGES) {
      if (child !== nodeId || path.has(parent)) continue;
      if (nodeRunStatus(NODE_MAP[parent])?.status === 'skipped') continue;
      path.add(parent);
      pending.push(parent);
    }
  }
  return path;
}

const TREE_RUN_LABELS = {
  matched: '命中', unmatched: '未命中', completed: '已计算',
  reused: '已复用', blocked: '受阻', skipped: '已跳过',
};

function renderTreeSvg() {
  const svg = document.getElementById('tree-svg');
  svg.setAttribute('width', String(Math.round(CANVAS_W * state.zoom)));
  svg.setAttribute('height', String(Math.round(CANVAS_H * state.zoom)));
  svg.setAttribute('viewBox', `0 0 ${CANVAS_W} ${CANVAS_H}`);
  document.getElementById('zoom-label').textContent = `${Math.round(state.zoom * 100)}%`;

  const focusedNode = svg.contains(document.activeElement) ? document.activeElement.dataset.nodeId : null;
  const path = focusedTreeNodes();
  const hitMap = getBatchHitMap();
  computeDynamicTreeLayout();

  const parts = [`<defs>
    <marker id="tree-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#94a3b8" />
    </marker>
  </defs>
  <rect class="leaf-rail" x="${LEAF_RAIL.x}" y="${LEAF_RAIL.y}" width="${LEAF_RAIL.width}" height="${LEAF_RAIL.height}" rx="12" />`];

  for (const [fromId, toId] of TREE_SEMANTIC_EDGES) {
    const from = NODE_MAP[fromId];
    const to = NODE_MAP[toId];
    if (to.role === 'leaf' && !state.currentOrder.includes(to.patternId)) continue;
    const kind = resolveDynamicEdgeKind(fromId, toId);
    const x1 = from.x + from.w / 2;
    const x2 = to.x - to.w / 2;
    const emphasis = path.size ? (path.has(fromId) && path.has(toId) ? 'on-path' : 'off-path') : '';
    const leafEdge = to.role === 'leaf'
      ? `data-leaf-edge="${to.patternId}" data-x1="${x1}" data-y1="${from.y}" data-x2="${x2}" data-y2="${to.y}"`
      : '';
    parts.push(`<path class="tree-edge ${kind} ${emphasis}" d="${treeEdgePath(x1, from.y, x2, to.y)}" ${leafEdge} marker-end="url(#tree-arrow)" />`);
  }

  const nodes = [
    ...TREE_NODES.filter((node) => node.role !== 'leaf'),
    ...state.currentOrder.map((id) => NODE_MAP[id]).filter(Boolean),
  ];
  for (const node of nodes) {
    const leaf = node.role === 'leaf';
    const left = node.x - node.w / 2;
    const top = node.y - node.h / 2;
    const rank = leaf ? state.currentOrder.indexOf(node.patternId) + 1 : null;
    const status = nodeRunStatus(node)?.status;
    const notice = status === 'matched' || status === 'blocked' ? TREE_RUN_LABELS[status] : '';
    const matched = status === 'matched' || (!state.runReport && leaf && hitMap[node.patternId] > 0);
    const emphasis = path.size && !path.has(node.id) && !notice ? 'off-path' : '';
    const classes = [
      'tree-node', `node-${node.role}`, emphasis,
      state.selectedNodeId === node.id && 'selected',
      matched && 'has-match',
      status === 'blocked' && 'is-blocked',
    ].filter(Boolean).join(' ');
    const label = [node.label, leaf && `顺序 ${rank}`, notice].filter(Boolean).join('，');
    const leafAttrs = leaf
      ? `data-leaf-id="${node.patternId}" aria-describedby="leaf-order-help" aria-keyshortcuts="ArrowUp ArrowDown" data-leaf-label="${escapeHtml(node.label)}" data-leaf-rank="${rank}"`
      : '';
    parts.push(`<g class="${classes}" data-node-id="${node.id}" tabindex="0" role="button" aria-expanded="${state.inspectorNodeId === node.id}" aria-controls="node-inspector" aria-label="${escapeHtml(label)}" ${leafAttrs}>
      <rect class="node-box" x="${left}" y="${top}" width="${node.w}" height="${node.h}" rx="10" />
      <text class="node-label" x="${leaf ? node.x + 6 : node.x}" y="${node.y}" text-anchor="middle" dominant-baseline="central">${node.label}</text>`);

    if (leaf) {
      const gripX = left + node.w - 14;
      const gripY = node.y - 4;
      parts.push(`<text class="leaf-rank" x="${left + 9}" y="${node.y}" dominant-baseline="central">P${rank}</text>
        <path class="leaf-grip" d="M ${gripX} ${gripY} h.1 m4 0 h.1 m-4.2 4 h.1 m4 0 h.1 m-4.2 4 h.1 m4 0 h.1" />`);
    }
    if (notice) {
      const x = left + node.w - 38;
      parts.push(`<rect class="node-notice" x="${x}" y="${top - 9}" width="38" height="16" rx="6" />
        <text class="node-notice-label" x="${x + 19}" y="${top + 2}" text-anchor="middle">${notice}</text>`);
    }
    parts.push('</g>');
  }

  svg.innerHTML = parts.join('');
  highlightTimingRows();
  if (focusedNode) focusTreeNode(focusedNode);
  positionInspector();
  svg.querySelectorAll('.tree-node').forEach((element) => {
    element.addEventListener('click', () => selectTreeNode(element.dataset.nodeId));
    element.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      event.preventDefault();
      selectTreeNode(element.dataset.nodeId);
    });
  });
}

function selectTreeNode(id) {
  state.inspectorNodeId = state.inspectorNodeId === id ? null : id;
  state.selectedNodeId = state.inspectorNodeId;
  const node = NODE_MAP[id];
  if (state.batchData) {
    if (node.role === 'leaf') {
      const clusterId = `pattern:${node.patternId}`;
      const cluster = state.batchData.scatterplot.clusters.some((item) => item.cluster_id === clusterId);
      state.selectedClusterId = state.selectedNodeId && cluster ? clusterId : null;
      state.selectedSampleId = null;
      state.brushedSampleIds = null;
    } else if (state.selectedNodeId && (id === 'gen' || id === 'comp')) {
      state.unmatchedOnly = true;
      document.getElementById('chk-unmatched-only').checked = true;
      state.selectedClusterId = null;
      state.selectedSampleId = null;
    }
    renderScatterplot();
    renderClusterList();
    renderClusterDetail();
  }
  renderTreeSvg();
  renderInspector();
  revealTimingNode();
}

function positionInspector() {
  const popover = document.getElementById('node-inspector');
  const anchor = state.inspectorNodeId && document.querySelector(`#tree-svg [data-node-id="${CSS.escape(state.inspectorNodeId)}"] .node-box`);
  if (!anchor) {
    popover.hidden = true;
    return;
  }
  const stage = document.getElementById('tree-stage').getBoundingClientRect();
  const target = anchor.getBoundingClientRect();
  if (!stage.width || target.bottom <= stage.top || target.top >= stage.bottom
      || target.right <= stage.left || target.left >= stage.right) {
    popover.hidden = true;
    return;
  }
  popover.hidden = false;
  const margin = 10;
  const right = target.right - stage.left + margin;
  const left = target.left - stage.left - popover.offsetWidth - margin;
  const maxX = stage.width - popover.offsetWidth - margin;
  const preferredX = right <= maxX ? right : left;
  const preferredY = target.top - stage.top + (target.height - popover.offsetHeight) / 2;
  popover.style.left = `${Math.max(margin, Math.min(maxX, preferredX))}px`;
  popover.style.top = `${Math.max(margin, Math.min(stage.height - popover.offsetHeight - margin, preferredY))}px`;
}

function dismissInspector(restoreFocus = false) {
  const id = state.inspectorNodeId;
  if (!id) return;
  state.inspectorNodeId = null;
  document.querySelector(`#tree-svg [data-node-id="${CSS.escape(id)}"]`)?.setAttribute('aria-expanded', 'false');
  positionInspector();
  if (restoreFocus) focusTreeNode(id);
}

function renderBatchNodeTime(node) {
  const batch = state.batchTiming;
  const timing = batch?.current.nodeTimings[node.id];
  if (!timing) return '';
  const previous = batch.previous?.nodeTimings?.[node.id];
  const basis = node.role === 'leaf' ? '仅统计执行到该判断的图片，含本步计算'
    : '仅统计执行过此处新算的图片，同一图片内多个算子耗时相加';
  const delta = previous ? formatCostDelta(timing.meanMs - previous.meanMs) : null;
  const comparison = delta ? `<span class="inspector-time-context" title="上批统计 ${previous.samples} 张">
    较第 ${batch.previous.batchIndex} 批 <span class="${delta.tone}">${renderReading(delta.text)}</span>
  </span>` : '';
  return `<div class="inspector-item">
    <span title="单图实测均值。${basis}">第 ${batch.current.batchIndex} 批均时</span>
    <div class="inspector-time-value">${renderReading(fmtMs(timing.meanMs))}
      <span class="inspector-time-context" title="${basis}">${timing.samples}/${batch.current.sampleCount} 张</span>${comparison}
    </div>
  </div>`;
}

function renderInspector() {
  const box = document.getElementById('node-inspector-content');
  const node = NODE_MAP[state.inspectorNodeId];
  const promote = document.getElementById('btn-promote-leaf');
  promote.hidden = node?.role !== 'leaf' || state.currentOrder.indexOf(node.patternId) <= 0;
  promote.disabled = !canReorder();
  if (!node) {
    positionInspector();
    return;
  }
  document.getElementById('inspector-title').textContent = node.label;
  const ctrlMs = nodeControlledMs(node);
  const run = nodeRunStatus(node);
  const hitMap = getBatchHitMap();
  const batchTotal = getBatchTotalCount();

  if (node.role === 'leaf') {
    const step = (state.plan?.pattern_steps || []).find((s) => s.pattern_id === node.patternId);
    const currMs = step ? (step.cumulative_cost_ms ?? step.marginal_estimated_cost_ms) : ctrlMs;
    // Group newly scheduled & reused ops by their visual tree nodes so names match the tree 1-to-1
    const reusedByNode = new Map();
    for (const r of (step?.reused_operations || [])) {
      const nd = opTreeNode(r.operation_id);
      const key = nd ? nd.id : r.operation_id;
      if (!reusedByNode.has(key)) {
        const srcLabel = state.patternsById[r.reused_from_pattern]?.label || r.reused_from_pattern;
        reusedByNode.set(key, `${nd ? nd.label : opLabel(r.operation_id)}(复用自${srcLabel})`);
      }
    }
    const newByNode = new Map();
    for (const n of (step?.newly_scheduled || [])) {
      const nd = opTreeNode(n.operation_id);
      const key = nd ? nd.id : n.operation_id;
      const cur = newByNode.get(key) || { label: nd ? nd.label : opLabel(n.operation_id), ms: 0 };
      cur.ms += n.estimated_cost_ms || 0;
      newByNode.set(key, cur);
    }
    const reusedNames = [...reusedByNode.values()].join('、') || '无';
    const newNames = [...newByNode.values()].map((x) => `${x.label}(${fmtMs(x.ms)})`).join('、') || '无';
    const batchHits = hitMap[node.patternId] || 0;
    const statusText = run
      ? `${TREE_RUN_LABELS[run.status] ?? run.status}${run.status === 'skipped' ? '' : ` · 单图实测 ${fmtMs(run.liveMs)}`}`
      : batchTotal > 0
        ? `本批命中 ${batchHits}/${batchTotal} 张 (${fmtPct(batchHits / batchTotal)})`
        : '';
    box.innerHTML = `<div class="inspector-grid">
      <div class="inspector-item"><span>执行顺序</span><strong>P${step?.priority_rank ?? '—'}</strong></div>
      <div class="inspector-item"><span title="从开始检测到本判断结束的预估耗时">累计预估</span><div class="inspector-time-value">${renderReading(fmtMs(currMs))}</div></div>
      <div class="inspector-item"><span title="本步骤新算和判断的预估耗时">本步预估</span><div class="inspector-time-value">${renderReading(fmtMs(step?.marginal_estimated_cost_ms))}</div></div>
      ${renderBatchNodeTime(node)}
      <div class="inspector-item"><span>本步新算</span><strong>${newNames}</strong></div>
      <div class="inspector-item"><span>本步复用</span><strong>${reusedNames}</strong></div>
      ${statusText ? `<div class="inspector-item"><span>运行状态</span><strong>${statusText}</strong></div>` : ''}
    </div>`;
    positionInspector();
    return;
  }

  const opsDetail = (node.ops || []).map((op) => `${opLabel(op)}: ${fmtMs(state.controlledCosts[op])}`).join(' | ') || '逻辑节点';
  const seq = nodeScheduleSeq(node);
  const aggComp = state.batchData?.batch?.aggregate?.operation_compute_counts || {};
  const aggReuse = state.batchData?.batch?.aggregate?.operation_reuse_counts || {};
  const batchOpStat = batchTotal > 0 && node.ops?.length
    ? `本批计算 ${node.ops.reduce((s, o) => s + (aggComp[o] || 0), 0)} 次 · 复用 ${node.ops.reduce((s, o) => s + (aggReuse[o] || 0), 0)} 次`
    : '';
  const runText = run ? `${TREE_RUN_LABELS[run.status] ?? run.status}${run.status === 'completed' || run.status === 'blocked' ? ` · 单图实测 ${fmtMs(run.liveMs)}` : ''}` : batchOpStat;
  box.innerHTML = `<div class="inspector-grid">
    <div class="inspector-item"><span>执行序号</span><strong>${seq ?? '—'}</strong></div>
    ${node.ops?.length ? `<div class="inspector-item"><span>计算预估</span><div class="inspector-time-value">${renderReading(fmtMs(ctrlMs))}</div></div>` : ''}
    ${renderBatchNodeTime(node)}
    <div class="inspector-item"><span>算子</span><strong>${opsDetail}</strong></div>
    ${runText ? `<div class="inspector-item"><span>运行状态</span><strong>${runText}</strong></div>` : ''}
  </div>`;
  positionInspector();
}

// ---------------- Prototype-Anchored Scatterplot Rendering ----------------

function getVisiblePoints() {
  const sc = state.batchData?.scatterplot;
  if (!sc) return [];
  if (!state.unmatchedOnly) return sc.points || [];
  return (sc.points || []).filter((p) => p.point_type !== 'matched_anchored');
}

function isScatterOutlier(point) {
  return !point.matched_pattern && (point.is_outlier ?? point.point_type === 'unmatched_outlier');
}

function renderScatterplot() {
  if (document.getElementById('view-tree').classList.contains('hidden')) return;
  const svg = document.getElementById('scatter-svg');
  const emptyEl = document.getElementById('scatter-empty');
  const method = document.getElementById('scatter-about');
  const sc = state.batchData?.scatterplot;
  const canSelect = Boolean(sc?.points?.length);
  const points = getVisiblePoints();
  const anchors = state.unmatchedOnly ? [] : (sc?.anchors || []).filter((anchor) => anchor.matched_count > 0);
  const hasOutliers = points.some(isScatterOutlier);
  document.getElementById('scatter-legend').hidden = !points.length || (!hasOutliers && !anchors.length);
  document.getElementById('legend-sample').hidden = !points.some((point) => !isScatterOutlier(point));
  document.getElementById('legend-outlier').hidden = !hasOutliers;
  document.getElementById('legend-anchor').hidden = !anchors.length;
  document.getElementById('scatter-controls').hidden = !canSelect;
  document.getElementById('cluster-sidebar').hidden = !points.length;
  document.getElementById('btn-scatter-select').disabled = !points.length;
  document.getElementById('btn-scatter-brush').disabled = !points.length;
  document.getElementById('chk-unmatched-only').disabled = !canSelect;
  document.getElementById('btn-scatter-clear').disabled = !(canSelect
    && (state.selectedClusterId || state.selectedSampleId || state.brushedSampleIds?.size));

  method.hidden = !sc;
  if (sc) {
    const { dimension_count, explained_variance_ratio } = sc.feature_space;
    const variance = explained_variance_ratio.reduce((sum, ratio) => sum + ratio, 0);
    document.getElementById('scatter-method').textContent =
      `PCA · ${dimension_count} 维特征 · 保留 ${Math.round(variance * 100)}% 方差`;
  }
  if (!points.length) {
    emptyEl.textContent = canSelect ? '无符合条件的样本' : '暂无散点';
    emptyEl.classList.remove('hidden');
    svg.innerHTML = '';
    return;
  }
  emptyEl.classList.add('hidden');

  const wrap = document.getElementById('scatter-canvas-wrap');
  const W = wrap.clientWidth || 400;
  const H = wrap.clientHeight || 280;
  const pad = 34;
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);

  const toX = (nx) => pad + ((nx + 1.05) / 2.1) * (W - pad * 2);
  const toY = (ny) => H - pad - ((ny + 1.05) / 2.1) * (H - pad * 2);
  const scaleR = (nr) => nr * (Math.min(W, H) - pad * 2) / 2.1;

  const clusters = sc.clusters || [];
  const hasFilter = Boolean(state.selectedClusterId || state.selectedSampleId || state.brushedSampleIds);

  const parts = [];

  // Grid & Axes centered at baseline (0, 0)
  const bx = toX(0);
  const by = toY(0);
  parts.push(`<line x1="${pad}" y1="${by}" x2="${W - pad}" y2="${by}" stroke="#cbd5e1" stroke-width="1" stroke-dasharray="3 3" />`);
  parts.push(`<line x1="${bx}" y1="${pad}" x2="${bx}" y2="${H - pad}" stroke="#cbd5e1" stroke-width="1" stroke-dasharray="3 3" />`);
  parts.push(`<text x="${W - pad}" y="${by - 5}" text-anchor="end" class="chart-axis-label">PC1</text>`);
  parts.push(`<text x="${bx + 5}" y="${pad + 8}" class="chart-axis-label">PC2</text>`);

  // Normal baseline crosshair
  parts.push(`<g class="baseline-mark">
    <circle cx="${bx}" cy="${by}" r="14" fill="rgba(16,185,129,0.08)" stroke="#10b981" stroke-width="1" stroke-dasharray="3 2" />
    <line x1="${bx - 5}" y1="${by}" x2="${bx + 5}" y2="${by}" stroke="#059669" stroke-width="1.6" />
    <line x1="${bx}" y1="${by - 5}" x2="${bx}" y2="${by + 5}" stroke="#059669" stroke-width="1.6" />
    <text x="${bx + 9}" y="${by + 14}" class="chart-baseline-label">正常基线</text>
  </g>`);

  // Draw cluster hulls (known pattern prototype clusters + unmatched clusters)
  for (const cl of clusters) {
    if (state.unmatchedOnly && cl.kind === 'known_pattern') continue;
    if (cl.kind === 'unmatched_outlier') continue;
    const cx = toX(cl.centroid_x);
    const cy = toY(cl.centroid_y);
    const r = Math.max(18, scaleR(cl.radius || 0.1));
    const col = clusterColor(cl);
    const isSel = state.selectedClusterId === cl.cluster_id;
    const op = hasFilter && !isSel ? 0.25 : 0.95;
    const dash = cl.kind === 'known_pattern' ? '5 3' : '3 3';
    parts.push(`<g class="scatter-hull" data-cluster-id="${escapeHtml(cl.cluster_id)}" opacity="${op}">
      <circle cx="${cx}" cy="${cy}" r="${r}" fill="${col}" fill-opacity="${isSel ? 0.18 : 0.08}" stroke="${col}" stroke-width="${isSel ? 2.4 : 1.4}" stroke-dasharray="${dash}" />
      ${isSel ? `<text x="${cx}" y="${cy - r - 6}" text-anchor="middle" class="chart-cluster-label">${escapeHtml(clusterDisplayName(cl))}</text>` : ''}
    </g>`);
  }

  // Draw pattern anchors as outlined squares, distinct from outlier diamonds.
  for (const anc of anchors) {
    const ax = toX(anc.x);
    const ay = toY(anc.y);
    const col = patternColor(anc.pattern_id);
    const cid = `pattern:${anc.pattern_id}`;
    const isSel = state.selectedClusterId === cid;
    const op = hasFilter && !isSel ? 0.35 : 1;
    parts.push(`<g class="scatter-anchor" data-cluster-id="${escapeHtml(cid)}" data-anchor-pid="${escapeHtml(anc.pattern_id)}" opacity="${op}">
      <rect x="${ax - 7}" y="${ay - 7}" width="14" height="14" rx="2" fill="white" stroke="${col}" stroke-width="2" />
    </g>`);
  }

  // Draw sample points
  const clusterById = Object.fromEntries(clusters.map((c) => [c.cluster_id, c]));
  const selectedPoints = [];
  for (const pt of points) {
    const px = toX(pt.x);
    const py = toY(pt.y);
    const cl = clusterById[pt.cluster_id];
    const outlier = isScatterOutlier(pt);
    const col = outlier ? 'var(--scatter-outlier)' : clusterColor(cl);

    let active = true;
    if (state.brushedSampleIds) {
      active = state.brushedSampleIds.has(pt.sample_id);
    } else if (state.selectedSampleId) {
      active = state.selectedSampleId === pt.sample_id;
    } else if (state.selectedClusterId) {
      active = state.selectedClusterId === pt.cluster_id;
    }

    const op = active ? 0.95 : 0.18;
    const isThisSelected = state.selectedSampleId === pt.sample_id;
    const strokeCol = isThisSelected ? '#0f172a' : '#ffffff';
    const strokeW = isThisSelected ? 2.8 : 1.35;
    const target = isThisSelected ? selectedPoints : parts;
    const attrs = `class="scatter-point" data-sample-id="${escapeHtml(pt.sample_id)}" fill="${col}" stroke="${strokeCol}" stroke-width="${strokeW}" opacity="${op}"`;

    if (outlier) {
      const size = isThisSelected ? 9 : 7;
      target.push(`<polygon ${attrs} points="${px},${py - size} ${px + size},${py} ${px},${py + size} ${px - size},${py}" />`);
    } else {
      const r = isThisSelected ? 8 : 6;
      target.push(`<circle ${attrs} cx="${px}" cy="${py}" r="${r}" />`);
    }
  }
  parts.push(...selectedPoints);

  // Brush overlay rect (empty until dragging)
  parts.push(`<rect id="brush-rect" x="0" y="0" width="0" height="0" fill="rgba(37,99,235,0.12)" stroke="#2563eb" stroke-width="1.4" stroke-dasharray="4 2" style="display:none;pointer-events:none" />`);
  svg.innerHTML = parts.join('');

  // Bind hover tooltip and click interactions
  const tooltip = document.getElementById('scatter-tooltip');
  const pointById = Object.fromEntries(points.map((p) => [p.sample_id, p]));

  svg.querySelectorAll('.scatter-hull, .scatter-anchor').forEach((el) => {
    el.addEventListener('click', (e) => {
      if (state.scatterMode === 'brush') return;
      e.stopPropagation();
      selectCluster(el.getAttribute('data-cluster-id'));
    });
  });

  svg.querySelectorAll('.scatter-point').forEach((el) => {
    el.addEventListener('mouseenter', (e) => {
      const pt = pointById[el.getAttribute('data-sample-id')];
      if (!pt) return;
      const rect = wrap.getBoundingClientRect();
      tooltip.innerHTML = `<strong>${escapeHtml(sampleFilename(pt))}</strong><span>${escapeHtml(sampleStatus(pt))}</span>`;
      tooltip.classList.remove('hidden');
      const x = Math.min(Math.max(8, rect.width - tooltip.offsetWidth - 8), Math.max(8, e.clientX - rect.left + 12));
      const preferredY = e.clientY - rect.top - tooltip.offsetHeight - 8;
      const y = preferredY >= 8 ? preferredY
        : Math.min(Math.max(8, rect.height - tooltip.offsetHeight - 8), e.clientY - rect.top + 14);
      tooltip.style.left = `${x}px`;
      tooltip.style.top = `${y}px`;
    });
    el.addEventListener('mouseleave', () => tooltip.classList.add('hidden'));
    el.addEventListener('click', (e) => {
      if (state.scatterMode === 'brush') return;
      e.stopPropagation();
      selectSample(el.getAttribute('data-sample-id'));
    });
  });

  // Brush drag interaction when scatterMode === 'brush'
  svg.onmousedown = null;
  if (state.scatterMode === 'brush') {
    svg.style.cursor = 'crosshair';
    svg.onmousedown = (downEvt) => {
      const rect = svg.getBoundingClientRect();
      const x0 = ((downEvt.clientX - rect.left) / rect.width) * W;
      const y0 = ((downEvt.clientY - rect.top) / rect.height) * H;
      const brushEl = svg.querySelector('#brush-rect');
      brushEl.style.display = 'block';
      brushEl.setAttribute('x', x0);
      brushEl.setAttribute('y', y0);
      brushEl.setAttribute('width', 0);
      brushEl.setAttribute('height', 0);

      const onMove = (moveEvt) => {
        const x1 = ((moveEvt.clientX - rect.left) / rect.width) * W;
        const y1 = ((moveEvt.clientY - rect.top) / rect.height) * H;
        brushEl.setAttribute('x', Math.min(x0, x1));
        brushEl.setAttribute('y', Math.min(y0, y1));
        brushEl.setAttribute('width', Math.abs(x1 - x0));
        brushEl.setAttribute('height', Math.abs(y1 - y0));
      };

      const onUp = (upEvt) => {
        window.removeEventListener('mousemove', onMove);
        window.removeEventListener('mouseup', onUp);
        const x1 = ((upEvt.clientX - rect.left) / rect.width) * W;
        const y1 = ((upEvt.clientY - rect.top) / rect.height) * H;
        brushEl.style.display = 'none';
        if (Math.abs(x1 - x0) < 6 && Math.abs(y1 - y0) < 6) return;

        const minX = Math.min(x0, x1);
        const maxX = Math.max(x0, x1);
        const minY = Math.min(y0, y1);
        const maxY = Math.max(y0, y1);
        const chosen = new Set();
        for (const pt of points) {
          const px = toX(pt.x);
          const py = toY(pt.y);
          if (px >= minX && px <= maxX && py >= minY && py <= maxY) {
            chosen.add(pt.sample_id);
          }
        }
        state.brushedSampleIds = chosen.size ? chosen : null;
        state.selectedClusterId = null;
        state.selectedSampleId = null;
        renderScatterplot();
        renderClusterList();
        renderClusterDetail();
      };

      window.addEventListener('mousemove', onMove);
      window.addEventListener('mouseup', onUp);
    };
  } else {
    svg.style.cursor = 'default';
  }
}

function selectCluster(clusterId) {
  dismissInspector();
  state.selectedClusterId = clusterId;
  state.selectedSampleId = null;
  state.brushedSampleIds = null;
  state.runReport = null;
  state.focusedSampleName = null;

  state.selectedNodeId = clusterId?.startsWith('pattern:')
    ? clusterId.slice('pattern:'.length) : clusterId ? 'gen' : null;
  renderTreeFocusChip();
  renderTreeSvg();
  renderInspector();
  renderScatterplot();
  renderClusterList();
  renderClusterDetail();
}

function selectSample(sampleId) {
  dismissInspector();
  state.selectedSampleId = sampleId;
  state.brushedSampleIds = null;
  const pt = (state.batchData?.scatterplot?.points || []).find((p) => p.sample_id === sampleId);
  const run = (state.batchData?.batch?.runs || []).find((r) => r.sample_id === sampleId);
  if (pt) {
    state.selectedClusterId = pt.cluster_id;
  }
  if (run) {
    state.runReport = run;
    state.focusedSampleName = run.sample_name || sampleId.slice(0, 10);
    state.selectedNodeId = run.matched_pattern || 'gen';
  }
  renderTreeFocusChip();
  renderTreeSvg();
  renderInspector();
  renderScatterplot();
  renderClusterList();
  renderClusterDetail();
}

function clearScatterSelection() {
  state.selectedClusterId = null;
  state.selectedSampleId = null;
  state.brushedSampleIds = null;
  state.runReport = null;
  state.focusedSampleName = null;
  state.selectedNodeId = null;
  dismissInspector();
  renderTreeFocusChip();
  renderTreeSvg();
  renderScatterplot();
  renderClusterList();
  renderClusterDetail();
}

function clusterDisplayName(cluster) {
  if (cluster.kind === 'unmatched_outlier') return '未成簇样本';
  if (cluster.kind !== 'unmatched_cluster') return cluster.label;
  const number = cluster.label.match(/#\d+$/)?.[0];
  return [cluster.is_suspicious ? '可疑簇' : '常规簇', number].filter(Boolean).join(' ');
}

function renderClusterList() {
  const listEl = document.getElementById('cluster-list');
  const hintEl = document.getElementById('cluster-count-hint');
  const sc = state.batchData?.scatterplot;
  if (!sc || !sc.clusters?.length) {
    listEl.innerHTML = '';
    hintEl.textContent = '';
    return;
  }

  const clusters = state.unmatchedOnly
    ? sc.clusters.filter((c) => c.kind !== 'known_pattern')
    : sc.clusters;
  hintEl.innerHTML = renderReading(clusters.length, '组');

  if (!clusters.length) {
    listEl.innerHTML = '<div class="cluster-empty">没有符合筛选条件的聚类。</div>';
    return;
  }
  listEl.innerHTML = clusters.map((c) => {
    const col = clusterColor(c);
    const active = state.selectedClusterId === c.cluster_id ? 'active' : '';
    const pct = c.batch_ratio * 100;
    const description = c.kind === 'unmatched_outlier' ? '聚类中未归组的样本' : c.label;
    return `<button type="button" class="cluster-item ${active}" data-cluster-id="${escapeHtml(c.cluster_id)}" aria-pressed="${Boolean(active)}" title="${escapeHtml(description)}">
      <span class="cluster-row-top">
        <span class="cluster-name-wrap">
          <span class="cluster-swatch" style="background:${col}"></span>
          <span class="cluster-name">${escapeHtml(clusterDisplayName(c))}</span>
        </span>
        <span class="cluster-metric">${renderReading(c.count, '张')} ${renderReading(fmtPct(c.batch_ratio))}</span>
      </span>
      <span class="cluster-bar-track">
        <span class="cluster-bar-fill" style="width:${pct}%;background:${col}"></span>
      </span>
    </button>`;
  }).join('');

  listEl.querySelectorAll('.cluster-item').forEach((el) => {
    el.addEventListener('click', () => selectCluster(el.getAttribute('data-cluster-id')));
  });
}

function sampleFilename(point) {
  return (point.sample_name || point.sample_id).split(/[\\/]/).filter(Boolean).at(-1) || point.sample_id;
}

function sampleStatus(point) {
  if (point.matched_pattern) return point.matched_pattern_label || '规则命中';
  return isScatterOutlier(point) ? '未命中 · 离群' : '未命中';
}

function renderSelectionMetrics(metrics) {
  return `<dl class="detail-kpis">${metrics.map(([label, value, unit]) =>
    `<div class="detail-kpi"><dt>${label}</dt><dd>${renderReading(value, unit)}</dd></div>`
  ).join('')}</dl>`;
}

function renderSampleList(points) {
  if (!points.length) return '';
  const row = (point) => `<li><button class="sample-chip" type="button" data-sid="${escapeHtml(point.sample_id)}"
    title="${escapeHtml(point.sample_name || point.sample_id)}">${escapeHtml(sampleFilename(point))}<span aria-hidden="true">›</span></button></li>`;
  return `<div class="selection-samples">
    <h4>样本</h4>
    <ul class="sample-chips">${points.slice(0, 3).map(row).join('')}</ul>
    ${points.length > 3 ? `<details class="side-disclosure sample-overflow">
      <summary>其余 ${points.length - 3} 张</summary>
      <ul class="sample-chips">${points.slice(3).map(row).join('')}</ul>
    </details>` : ''}
  </div>`;
}

function renderSelectionEvidence(title, note, tags = '') {
  if (!note && !tags) return '';
  return `<details class="side-disclosure selection-evidence">
    <summary>${title}</summary>
    ${note ? `<p class="detail-note">${note}</p>` : ''}
    ${tags ? `<div class="detail-tags">${tags}</div>` : ''}
  </details>`;
}

function renderFeatureTags(features) {
  return (features || []).map((feature) => {
    const zScore = feature.z_score;
    const value = Number.isFinite(zScore) ? `z = ${zScore > 0 ? '+' : ''}${zScore}` : feature.rule;
    return `<span class="detail-tag">${escapeHtml(feature.label)} ${escapeHtml(value || '')}</span>`;
  }).join('');
}

function renderClusterDetail() {
  const box = document.getElementById('cluster-detail');
  const sc = state.batchData?.scatterplot;
  if (!sc) {
    box.hidden = true;
    box.innerHTML = '';
    return;
  }

  if (state.brushedSampleIds?.size) {
    box.hidden = false;
    const points = (sc.points || []).filter((point) => state.brushedSampleIds.has(point.sample_id));
    const matched = points.filter((point) => point.matched_pattern).length;
    const outliers = points.filter(isScatterOutlier).length;
    const counts = new Map();
    for (const point of points) {
      const label = sampleStatus(point);
      counts.set(label, (counts.get(label) || 0) + 1);
    }
    const tags = [...counts].map(([label, count]) => `<span class="detail-tag">${escapeHtml(label)} ${count} 张</span>`).join('');
    box.innerHTML = `
      <div class="detail-header"><h3 class="detail-title">框选结果</h3><span class="side-meta">占本批 ${renderReading(fmtPct(points.length / (sc.summary.total_samples || 1)))}</span></div>
      ${renderSelectionMetrics([['已框选', points.length, '张'], ['规则命中', matched, '张'], ['离群', outliers, '张']])}
      ${renderSelectionEvidence('类型分布', '', tags)}
      ${renderSampleList(points)}
    `;
    return;
  }

  const sample = (sc.points || []).find((point) => point.sample_id === state.selectedSampleId);
  if (sample) {
    box.hidden = false;
    const [estimate, unit] = fmtMs(sample.total_controlled_ms).split(' ');
    const metrics = [['耗时估算', estimate, unit]];
    if (Number.isFinite(sample.anomaly_score)) metrics.push(['异常分', fmtPct(sample.anomaly_score)]);
    box.innerHTML = `
      <div class="detail-header">
        <h3 class="detail-title sample-detail-title" title="${escapeHtml(sample.sample_name || sample.sample_id)}">${escapeHtml(sampleFilename(sample))}</h3>
        <button type="button" class="btn-inline" data-back-cluster="${escapeHtml(sample.cluster_id)}">返回聚类</button>
      </div>
      <p class="selection-state">${escapeHtml(sampleStatus(sample))}</p>
      ${renderSelectionMetrics(metrics)}
      <dl class="selection-work"><div><dt>新算</dt><dd>${renderReading(sample.computed_ops.length, '项')}</dd></div>
        <div><dt>复用</dt><dd>${renderReading(sample.reused_ops.length, '项')}</dd></div></dl>
      ${renderSelectionEvidence('特征说明', escapeHtml(sample.positioning_note || ''), renderFeatureTags(sample.top_deviating_features))}
    `;
    return;
  }

  const cluster = (sc.clusters || []).find((entry) => entry.cluster_id === state.selectedClusterId);
  box.hidden = !cluster;
  if (!cluster) {
    box.innerHTML = '';
    return;
  }
  const known = cluster.kind === 'known_pattern';
  const metricLabel = known ? '单图估算' : '平均异常分';
  const metricValue = known ? fmtMs(cluster.mean_controlled_ms) : fmtPct(cluster.mean_anomaly_score);
  const note = known
    ? (cluster.anchor_source === 'verified_cases' ? '参考案例特征原型' : '规则方向锚点')
    : cluster.nearest_pattern
      ? `高维近邻 <strong>${escapeHtml(cluster.nearest_pattern.label)}</strong> · 距离 ${escapeHtml(cluster.nearest_pattern.high_d_distance)}`
      : '';
  const rank = known && cluster.current_priority_rank != null
    ? `<div><dt>执行顺序</dt><dd>${renderReading(`P${cluster.current_priority_rank}`)}</dd></div>` : '';
  box.innerHTML = `
    <div class="cluster-selection" aria-label="${escapeHtml(clusterDisplayName(cluster))}详情">
      <dl class="selection-work cluster-selection-metrics">
        <div><dt>${metricLabel}</dt><dd>${renderReading(metricValue)}</dd></div>
        ${rank}
      </dl>
      ${renderSelectionEvidence('特征说明', note, renderFeatureTags(cluster.top_features))}
      ${renderSampleList((sc.points || []).filter((point) => point.cluster_id === cluster.cluster_id))}
    </div>
  `;
}

// ---------------- Order Timing ----------------

function highlightTimingRows() {
  const id = state.selectedNodeId;
  document.querySelectorAll('#timing-chart .timing-row').forEach((row) => {
    const { timingNode, beforeOwner, afterOwner } = row.dataset;
    const selected = Boolean(id && [timingNode, beforeOwner, afterOwner].includes(id));
    row.classList.toggle('is-linked', selected);
    if (row.hasAttribute('aria-pressed')) row.setAttribute('aria-pressed', String(selected));
  });
}

function revealTimingNode() {
  document.querySelectorAll('#timing-chart .timing-rows').forEach((scroller) => {
    const row = scroller.querySelector('.is-linked');
    if (!row) return;
    const bounds = scroller.getBoundingClientRect();
    const item = row.getBoundingClientRect();
    if (item.top < bounds.top) scroller.scrollTop += item.top - bounds.top;
    else if (item.bottom > bounds.bottom) scroller.scrollTop += item.bottom - bounds.bottom;
  });
}

function prioritizeTimingRows(rows) {
  const leading = new Set(rows.filter(({ impact }) => impact >= 0.005)
    .sort((a, b) => b.impact - a.impact).slice(0, 3));
  return [...leading, ...rows.filter((row) => !leading.has(row))];
}

function timingOwnerName(id) {
  return id === '__completion__' ? '未匹配通用补齐' : (NODE_MAP[id]?.label || state.patternsById[id]?.label || id);
}

function renderTimingPair(ms, delta) {
  const { text, tone } = formatCostDelta(delta);
  const rounded = Number.isFinite(delta) && Math.abs(delta) >= 0.005
    && Math.abs(delta) < (ms >= 1000 ? 10 : 0.1) && ms >= 10;
  const change = delta === null ? '' : (tone ? text : '0 ms');
  return `<span class="timing-pair">
    <span class="timing-current">${rounded ? '<span aria-hidden="true">≈</span>' : ''}${renderReading(fmtMs(ms))}</span>
    ${change ? `<span class="timing-change ${tone}">${renderReading(change)}</span>` : ''}
  </span>`;
}

function renderLeafTimingTrack(beforeMs, afterMs, limit) {
  const current = afterMs / limit * 100;
  const previous = Number.isFinite(beforeMs) ? beforeMs / limit * 100 : null;
  const delta = previous === null ? null : afterMs - beforeMs;
  const { tone } = formatCostDelta(delta);
  const distance = previous === null ? 0 : Math.abs(current - previous);
  const overlap = previous !== null && distance < 1;
  const comparison = previous === null ? '' : `<span class="timing-connector ${tone}" style="left:${Math.min(previous, current)}%;width:${distance}%"></span>
    <span class="timing-dot before" style="left:${previous}%"></span>`;
  const direction = overlap && tone ? `<span class="timing-direction ${tone}"></span>` : '';
  return `<span class="timing-track${overlap ? ' same-position' : ''}" style="--current:${current}%" aria-hidden="true">
    <span class="timing-duration"></span>${comparison}<span class="timing-dot after"></span>${direction}</span>`;
}

function renderComputeTrack(beforeMs, afterMs, limit, delta) {
  const current = afterMs / limit * 100;
  const previous = beforeMs === null ? null : beforeMs / limit * 100;
  const { tone } = formatCostDelta(delta);
  const comparison = previous === null ? '' : `<svg class="timing-start-connector ${tone}" viewBox="0 0 100 20" preserveAspectRatio="none" focusable="false">
    <line x1="${previous}" y1="5" x2="${current}" y2="15" vector-effect="non-scaling-stroke" />
    </svg><span class="timing-dot before" style="left:${previous}%"></span>`;
  return `<span class="timing-track timing-start-track${previous === null ? '' : ' has-previous'}" style="--current:${current}%" aria-hidden="true">
    ${comparison}<span class="timing-dot after"></span></span>`;
}

function renderTimingLeaves(steps) {
  const rows = prioritizeTimingRows([...steps].map(([id, step]) => ({
    id, ...step, impact: Math.max(Math.abs(step.stepDelta), Math.abs(step.cumulativeDelta)),
  })));
  const stepLimit = Math.max(1, ...rows.flatMap(({ before, after }) => [before?.marginal_estimated_cost_ms ?? 0, after.marginal_estimated_cost_ms]));
  const cumulativeLimit = Math.max(1, ...rows.flatMap(({ before, after }) => [before?.cumulative_cost_ms ?? 0, after.cumulative_cost_ms]));
  const items = rows.map(({ id, before, after, stepDelta, cumulativeDelta }) => {
    const label = timingOwnerName(id);
    const title = `${label}，第 ${after.priority_rank} 位。`
      + `本步预估 ${fmtMs(after.marginal_estimated_cost_ms)}，累计到此 ${fmtMs(after.cumulative_cost_ms)}。`
      + (before ? `与上次相比，本步 ${formatCostDelta(stepDelta).text}，累计 ${formatCostDelta(cumulativeDelta).text}。`
        + `上次本步 ${fmtMs(before.marginal_estimated_cost_ms)}，累计 ${fmtMs(before.cumulative_cost_ms)}。` : '');
    return `<button type="button" class="timing-row timing-leaf-row"
      data-timing-node="${escapeHtml(id)}" aria-pressed="false" title="${escapeHtml(title)}" aria-label="${escapeHtml(title)}">
      <span class="timing-node-label"><span class="timing-rank">P${after.priority_rank}</span> ${escapeHtml(label)}</span>
      <span class="timing-leaf-measure">
        ${renderLeafTimingTrack(before?.marginal_estimated_cost_ms, after.marginal_estimated_cost_ms, stepLimit)}
        ${renderTimingPair(after.marginal_estimated_cost_ms, stepDelta)}
      </span>
      <span class="timing-leaf-measure">
        ${renderLeafTimingTrack(before?.cumulative_cost_ms, after.cumulative_cost_ms, cumulativeLimit)}
        ${renderTimingPair(after.cumulative_cost_ms, cumulativeDelta)}
      </span>
    </button>`;
  });
  return `<section class="timing-leaves" aria-label="检测节点的本步和累计耗时">
    <div class="timing-leaf-head" aria-hidden="true"><span>检测节点</span>
      <span class="timing-scale-label"><span>本步</span><span>0–${fmtMs(stepLimit)}</span></span>
      <span class="timing-scale-label"><span>累计到此</span><span>0–${fmtMs(cumulativeLimit)}</span></span></div>
    <div class="timing-rows timing-leaf-rows">${items.join('')}</div>
  </section>`;
}

function renderComputeTiming(operations) {
  if (!operations.size) return '';
  const ordered = [...operations].map(([operation, entry]) => {
    const moved = Boolean(entry.before && entry.before.pattern_id !== entry.after.pattern_id);
    const impact = Math.max(Math.abs(entry.delta), moved ? (state.controlledCosts[operation] ?? 0.005) : 0);
    return { operation, ...entry, moved, impact };
  }).sort((a, b) => a.after.execution_sequence - b.after.execution_sequence);
  const limit = Math.max(1, ...ordered.flatMap(({ beforeMs, afterMs }) => [beforeMs ?? 0, afterMs]));
  let lastRoute = '';
  const items = prioritizeTimingRows(ordered).map(({ operation, before, after, beforeMs, afterMs, delta, moved }) => {
    const track = renderComputeTrack(beforeMs, afterMs, limit, delta);
    const currentOwner = timingOwnerName(after.pattern_id);
    const previousOwner = before && timingOwnerName(before.pattern_id);
    const routeKey = moved ? `${before.pattern_id}→${after.pattern_id}` : '';
    const route = moved && routeKey !== lastRoute ? `<div class="timing-transfer-route" aria-hidden="true">
      <span class="timing-route-caption">首次触发</span><span class="timing-route-node">${escapeHtml(previousOwner)}</span>
      <span class="timing-route-arrow"></span><strong class="timing-route-node">${escapeHtml(currentOwner)}</strong></div>` : '';
    lastRoute = routeKey;
    const title = `${opLabel(operation)}，本次预计 ${fmtMs(afterMs)} 开始，由${currentOwner}首次触发。`
      + (beforeMs !== null ? `上次 ${fmtMs(beforeMs)} 开始，由${previousOwner}首次触发，变化 ${formatCostDelta(delta).text}。` : '');
    const id = opTreeNode(operation)?.id;
    const tag = id ? 'button' : 'div';
    const control = id ? `type="button" data-timing-node="${escapeHtml(id)}" aria-pressed="false" aria-label="${escapeHtml(title)}"` : '';
    return `${route}<${tag} class="timing-row timing-compute-row" ${control} title="${escapeHtml(title)}"
      data-before-owner="${escapeHtml(before?.pattern_id)}" data-after-owner="${escapeHtml(after.pattern_id)}">
      <span class="timing-node-label">${escapeHtml(opLabel(operation))}</span>${track}${renderTimingPair(afterMs, delta)}</${tag}>`;
  });
  return `<section class="timing-compute" aria-labelledby="timing-compute-heading">
    <header class="timing-compute-axis">
      <h3 id="timing-compute-heading">计算开始时间</h3>
      <span class="timing-ticks" aria-hidden="true"><span>0</span><span>${fmtMs(limit / 2)}</span><span>${fmtMs(limit)}</span></span>
    </header>
    <div class="timing-rows timing-compute-rows">${items.join('')}</div>
  </section>`;
}

function renderTimingChart() {
  const timing = state.planTimingComparison;
  if (!timing) return;
  document.getElementById('timing-previous-key').hidden = !timing.hasPreviousOrder;
  document.getElementById('timing-chart').innerHTML = renderTimingLeaves(timing.steps)
    + renderComputeTiming(timing.operations);
  highlightTimingRows();
}

// ---------------- Pattern Order ----------------

function updateStats() {
  const estimate = state.plan?.summary;
  document.getElementById('stat-full-ms').innerHTML = renderReading(fmtMs(estimate?.worst_case_full_cost_ms));
  document.getElementById('stat-saved-ms').innerHTML = renderReading(fmtMs(estimate?.estimated_reuse_savings_ms));
}

function focusTreeNode(id) {
  const node = document.querySelector(`#tree-svg [data-node-id="${CSS.escape(id)}"]`);
  node?.focus({ preventScroll: true });
  return node;
}

function canReorder() {
  return state.plan !== null && !state.orderPending && !state.batchRunning;
}

function updateOrderControls() {
  const enabled = canReorder();
  const preset = document.getElementById('tree-order-preset');
  preset.disabled = !enabled;
  preset.querySelector('[value="frequency"]').disabled = !state.batchData;
  document.getElementById('btn-promote-leaf').disabled = !enabled;
  document.querySelectorAll('.bh-restore-btn').forEach((button) => { button.disabled = !enabled; });
  document.getElementById('btn-batch-run').disabled = !enabled || !document.getElementById('dataset-select').value;
  const nextButton = document.getElementById('btn-batch-next');
  nextButton.disabled = !enabled || !state.batchHasMore;
  for (const id of ['dataset-select', 'batch-size-select', 'btn-pick-folder']) {
    document.getElementById(id).disabled = state.batchRunning;
  }
  document.getElementById('tree-svg').classList.toggle('order-locked', !enabled);
}

async function applyNewOrder(nextOrder, focusId = null, movement = null) {
  if (!canReorder() || nextOrder.every((id, index) => id === state.currentOrder[index])) return false;
  const feedback = document.getElementById('order-feedback');
  state.orderPending = true;
  feedback.textContent = '更新顺序…';
  feedback.classList.remove('error');
  updateOrderControls();
  try {
    const [plan] = await Promise.all([requestPlan(nextOrder, state.currentOrder), movement]);
    state.planTimingComparison = comparePlanTimings(state.plan, plan);
    state.currentOrder = nextOrder;
    state.plan = plan;
    state.runReport = null;
    state.focusedSampleName = null;
    document.getElementById('run-summary')?.classList.add('hidden');
    renderTreeFocusChip();
    renderPlan();
    if (focusId && !document.getElementById('view-tree').classList.contains('hidden')) {
      const leaf = focusTreeNode(focusId);
      leaf?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      if (leaf) {
        leaf.classList.add('leaf-moved');
        setTimeout(() => leaf.classList.remove('leaf-moved'), 1150);
      }
    }
    const position = focusId ? `已移至第 ${nextOrder.indexOf(focusId) + 1} 位` : '已更新顺序';
    feedback.textContent = position;
    return true;
  } catch (error) {
    await movement;
    feedback.textContent = error.message;
    feedback.classList.add('error');
    return false;
  } finally {
    state.orderPending = false;
    updateOrderControls();
  }
}

function applyFrequencyOrder() {
  const suggested = state.batchData?.scatterplot?.summary?.frequency_suggested_order;
  if (!suggested?.length) return;
  const remaining = state.currentOrder.filter((id) => !suggested.includes(id));
  applyNewOrder([...suggested, ...remaining]);
}

async function requestPlan(order, previousOrder = null) {
  const response = await fetch('/api/detection/priority/plan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pattern_order: order, previous_order: previousOrder }),
  });
  if (!response.ok) throw new Error('更新检测顺序失败，请重试');
  return response.json();
}

function renderPlan() {
  updateStats();
  renderTimingChart();
  renderTreeSvg();
  renderInspector();
  updateOrderControls();
}

function renderScreening(summary = null, batchLabel = '', message = '暂无批次', phase = 'idle') {
  const status = document.getElementById('screening-message');
  const metrics = document.getElementById('screening-metrics');
  const badge = document.getElementById('screening-batch-label');
  const detail = document.getElementById('screening-detail');
  metrics.hidden = true;
  detail.hidden = true;
  badge.hidden = !batchLabel;
  badge.textContent = batchLabel;
  status.dataset.state = phase;
  if (!summary) {
    status.textContent = message;
    return;
  }

  const { available, input_count, filtered_count, retained_count, failed_count, outside_route_count, elapsed_ms } = summary;
  const completed = filtered_count + retained_count;
  const timeAvailable = Number.isFinite(elapsed_ms);
  metrics.hidden = !input_count;
  document.getElementById('screening-input').innerHTML = renderReading(input_count, '张');
  const filtered = document.getElementById('screening-filtered');
  const retained = document.getElementById('screening-retained');
  const time = document.getElementById('screening-time');
  filtered.parentElement.hidden = retained.parentElement.hidden = !completed;
  time.parentElement.hidden = !timeAvailable;
  filtered.innerHTML = renderReading(filtered_count, '张');
  retained.innerHTML = renderReading(retained_count, '张');
  time.innerHTML = timeAvailable ? renderReading(fmtMs(elapsed_ms)) : '';

  if (!input_count) {
    status.textContent = available ? '本批无候选' : '本批无候选 · 筛选服务未配置';
    status.dataset.state = available ? 'empty' : 'pending';
  } else if (!available) {
    status.textContent = '筛选服务未配置';
    status.dataset.state = 'pending';
  } else if (failed_count) {
    status.textContent = `${failed_count} 张筛选失败`;
    status.dataset.state = 'error';
  } else {
    status.textContent = '筛选完成';
    status.dataset.state = 'complete';
  }

  detail.textContent = input_count > 0 && outside_route_count > 0
    ? `未进入筛选 ${outside_route_count} 张` : '';
  detail.hidden = !detail.textContent;
}

const BATCH_HISTORY_KEY = 'detection_tree_batch_history_v1';

function loadBatchHistory() {
  try {
    const raw = localStorage.getItem(BATCH_HISTORY_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    state.batchHistory = Array.isArray(parsed) ? parsed : [];
  } catch {
    state.batchHistory = [];
  }
}

function saveBatchHistory() {
  try {
    localStorage.setItem(BATCH_HISTORY_KEY, JSON.stringify(state.batchHistory.slice(-30)));
  } catch {
    // ignore storage quota errors
  }
}

function formatCostDelta(ms, ratio = null) {
  if (!Number.isFinite(ms)) return { text: '—', tone: '' };
  if (Math.abs(ms) < 0.005) return { text: '持平', tone: '' };
  const sign = ms > 0 ? '+' : '−';
  const percent = Number.isFinite(ratio) && Math.abs(ratio) >= 0.05
    ? ` (${ratio > 0 ? '+' : '−'}${Math.abs(ratio).toFixed(1)}%)` : '';
  return { text: `${sign}${fmtMs(Math.abs(ms))}${percent}`, tone: ms < 0 ? 'delta-good' : 'delta-warn' };
}

function renderBatchHistory() {
  const box = document.getElementById('batch-history-box');
  const recentList = document.getElementById('batch-history-list');
  const older = document.getElementById('batch-history-older');
  const olderList = document.getElementById('batch-history-older-list');
  const items = [...state.batchHistory].reverse();
  box.classList.toggle('hidden', !items.length);
  older.hidden = items.length <= 3;
  if (older.hidden) older.open = false;
  document.getElementById('batch-history-older-label').textContent = `更早的 ${Math.max(0, items.length - 3)} 批`;

  const row = (rec, index) => {
    const estimatedDelta = formatCostDelta(rec.deltaMean, rec.deltaPct);
    const measured = Number.isFinite(rec.realMeanMs);
    const measuredDelta = formatCostDelta(rec.realDeltaMs, rec.realDeltaPct);
    const delta = measured ? measuredDelta : estimatedDelta;
    const deltaMs = measured ? rec.realDeltaMs : rec.deltaMean;
    const basis = Number.isFinite(rec.prevBatchIndex) ? `较第 ${rec.prevBatchIndex} 批` : '较上批';
    const comparison = Number.isFinite(deltaMs) ? `${basis} ${delta.text}` : '';
    const shortDelta = Number.isFinite(deltaMs) ? formatCostDelta(deltaMs).text : '';
    const timeLabel = measured ? '实测' : '估算';
    return `<article class="batch-history-item">
      <div class="bh-top">
        <div class="bh-label">
          <h3>第 ${rec.batchIndex} 批</h3>
          <span class="bh-sample-counts">${renderReading(rec.sampleCount, '张')} <span>命中 ${renderReading(rec.matchedCount)}</span></span>
        </div>
        <div class="bh-cost" role="group" aria-label="单图${timeLabel}">
          ${renderReading(fmtMs(measured ? rec.realMeanMs : rec.meanMs))}
          <span class="bh-change" title="${comparison}">${timeLabel}${shortDelta ? ` <span class="${delta.tone}">${renderReading(shortDelta)}</span>` : ''}</span>
        </div>
        <button class="bh-restore-btn" type="button" data-history-index="${items.length - index - 1}" ${canReorder() ? '' : 'disabled'}>恢复顺序</button>
      </div>
      <div class="bh-secondary">
        <details class="side-disclosure bh-details">
          <summary>明细</summary>
          <dl>
            ${rec.datasetLabel ? `<div><dt>样本集</dt><dd>${escapeHtml(rec.datasetLabel)}</dd></div>` : ''}
            ${Number.isFinite(rec.realTotalMs) ? `<div><dt>累计实测</dt><dd>${renderReading(fmtMs(rec.realTotalMs))}</dd></div>` : ''}
            ${comparison && measured ? `<div><dt>实测对比</dt><dd>${comparison}</dd></div>` : ''}
            <div><dt>单图估算</dt><dd>${renderReading(fmtMs(rec.meanMs))}</dd></div>
            <div><dt>累计估算</dt><dd>${renderReading(fmtMs(rec.totalMs))}</dd></div>
            ${Number.isFinite(rec.deltaMean) ? `<div><dt>估算对比</dt><dd>${basis} ${estimatedDelta.text}</dd></div>` : ''}
            ${rec.matchedMeanMs != null ? `<div><dt>命中均时估算</dt><dd>${renderReading(fmtMs(rec.matchedMeanMs))}</dd></div>` : ''}
            <div><dt>首检模式</dt><dd>${escapeHtml(rec.topPatternLabel || '—')}</dd></div>
          </dl>
        </details>
      </div>
    </article>`;
  };
  recentList.innerHTML = items.slice(0, 3).map(row).join('');
  olderList.innerHTML = items.slice(3).map((rec, index) => row(rec, index + 3)).join('');
}

function renderBatchResult(record, scatter, aggregate) {
  const range = record.offsetStart === record.offsetEnd
    ? String(record.offsetStart) : `${record.offsetStart}–${record.offsetEnd}`;
  const meanElapsed = Number.isFinite(record.realMeanMs) ? fmtMs(record.realMeanMs) : '—';
  const [realMean, realUnit = ''] = meanElapsed.split(' ');
  document.getElementById('batch-result').hidden = false;
  document.getElementById('batch-result-label').innerHTML =
    `<span class="batch-result-source">${escapeHtml(record.datasetLabel)}</span> <span>第 ${renderReading(record.batchIndex)} 批</span> <span>样本 ${renderReading(range)}</span>`;
  document.getElementById('batch-image-count').textContent = record.sampleCount;
  document.getElementById('batch-match-count').textContent = record.matchedCount;
  document.getElementById('batch-real-mean').textContent = realMean;
  document.getElementById('batch-real-unit').textContent = realUnit;
  const realChange = document.getElementById('batch-real-change');
  const hasComparison = Number.isFinite(record.realDeltaMs);
  const realDelta = formatCostDelta(record.realDeltaMs);
  realChange.hidden = !hasComparison;
  realChange.innerHTML = hasComparison
    ? `<span>较第 ${record.prevBatchIndex} 批</span> <span class="${realDelta.tone}">${renderReading(realDelta.text)}</span>` : '';
  const distribution = document.getElementById('batch-distribution');
  distribution.hidden = !scatter.unmatched_full_count && !scatter.incomplete_count;
  const candidates = [
    ['通用候选', scatter.unmatched_full_count],
    ['其中离群', scatter.outlier_count],
    ['检测未完成', scatter.incomplete_count],
  ];
  distribution.innerHTML = candidates.filter(([, count]) => count > 0).map(([label, count]) =>
    `<div><dt>${label}</dt><dd>${renderReading(count, '张')}</dd></div>`
  ).join('');
  document.getElementById('btn-batch-screening').hidden = false;

  const details = document.getElementById('batch-details');
  const compared = formatCostDelta(record.deltaMean, record.deltaPct);
  const matchedCompared = formatCostDelta(record.deltaMatched);
  const measuredCompared = formatCostDelta(record.realDeltaMs, record.realDeltaPct);
  const measuredComparison = hasComparison ? `<div class="batch-compare-line">
    较第 ${record.prevBatchIndex} 批 · 单图实测 <strong class="${measuredCompared.tone}">${measuredCompared.text}</strong>
  </div>` : '';
  const matchedEstimate = record.matchedMeanMs == null ? '' : `<div><dt>命中单图估算</dt><dd>${renderReading(fmtMs(record.matchedMeanMs))}</dd></div>`;
  const comparison = record.deltaMean == null ? '' : `<div class="batch-compare-line">
    较第 ${record.prevBatchIndex} 批 · 单图估算 <span class="${compared.tone}">${compared.text}</span>
    ${record.deltaMatched == null ? '' : ` · 命中单图估算 <span class="${matchedCompared.tone}">${matchedCompared.text}</span>`}
  </div>`;
  details.innerHTML = `
    <dl class="batch-value-list">
      <div><dt>单图平均实测</dt><dd>${renderReading(meanElapsed)}</dd></div>
      <div><dt>累计实测</dt><dd>${renderReading(fmtMs(record.realTotalMs))}</dd></div>
      <div><dt>单图估算</dt><dd>${renderReading(fmtMs(record.meanMs))}</dd></div>
      <div><dt>累计估算</dt><dd>${renderReading(fmtMs(record.totalMs))}</dd></div>
      ${matchedEstimate}
    </dl>
    <div class="batch-detail-inline">
      <h4>单图平均计算量</h4>
      <dl class="selection-work">
        <div><dt>新算</dt><dd>${renderReading(aggregate.mean_operations_computed, '项')}</dd></div>
        <div><dt>复用</dt><dd>${renderReading(aggregate.mean_operations_reused, '项')}</dd></div>
        <div><dt>跳过</dt><dd>${renderReading(aggregate.mean_patterns_skipped, '个模式')}</dd></div>
      </dl>
    </div>
    ${measuredComparison}
    ${comparison}
  `;
  details.hidden = false;
}

// ---------------- Batch & Single Execution ----------------

async function runBatchAndScatter(useNextOffset = false) {
  if (!canReorder() || (useNextOffset && !state.batchHasMore)) return;
  const btn = document.getElementById('btn-batch-run');
  const feedback = document.getElementById('batch-feedback');
  const screeningButton = document.getElementById('btn-batch-screening');
  const batchSizeInput = document.getElementById('batch-size-select');
  const enteredSize = Number(batchSizeInput.value || 100);
  const batchSize = Math.min(1000, Math.max(1, Math.trunc(enteredSize)));
  batchSizeInput.value = String(batchSize);
  const folder = state.customFolders[document.getElementById('dataset-select').value];
  const offset = useNextOffset ? state.batchOffset : 0;

  if (!folder?.files.length) {
    alert('请先选择图片文件夹。');
    return;
  }
  const files = folder.files.slice(offset, offset + batchSize);
  if (!files.length) {
    alert('文件夹已处理完，点「运行本批」可从头开始。');
    return;
  }

  const form = new FormData();
  form.append('pattern_order', JSON.stringify(state.currentOrder));
  form.append('pixel_only', 'false');
  form.append('batch_size', String(batchSize));
  form.append('offset', String(offset));

  for (const file of files) {
    form.append('files', file);
  }

  state.batchRunning = true;
  updateOrderControls();
  renderScreening(null, '', '本批检测中…', 'running');
  btn.textContent = '检测中…';
  feedback.hidden = false;
  feedback.dataset.state = 'running';
  screeningButton.hidden = true;
  feedback.textContent = '正在读取样本…';

  let polling = true;
  let phase = 'tree';
  const progressTimer = setInterval(async () => {
    try {
      const pRes = await fetch('/api/detection/priority/batch-progress');
      if (!pRes.ok) return;
      const p = await pRes.json();
      if (!polling || !p.running || !p.total) return;
      if (p.stage === 'screening' && p.matched_count > 0) {
        if (phase !== 'screening') {
          phase = 'screening';
          btn.textContent = '筛选中…';
          renderScreening(null, '', '筛选中…', 'running');
        }
        feedback.textContent = '二次筛选中';
      } else if (phase === 'tree') {
        feedback.innerHTML = `<span>检测中</span> ${renderReading(`${p.done}/${p.total}`, '张')} ${renderReading(p.elapsed_s, '秒')}`;
      }
    } catch {
      // ignore transient polling errors
    }
  }, 1000);

  try {
    const res = await fetch('/api/detection/priority/batch-scatter', { method: 'POST', body: form });
    const data = await res.json();
    if (!res.ok) throw new Error(data?.error?.message || '分批运行失败');

    polling = false;
    state.batchData = data;
    dismissInspector();
    state.selectedNodeId = null;
    state.runReport = null;
    state.focusedSampleName = null;
    state.selectedSampleId = null;
    state.brushedSampleIds = null;
    state.selectedClusterId = null;
    state.batchOffset = offset + files.length;

    const scSum = data.scatterplot.summary;
    state.batchHasMore = state.batchOffset < folder.files.length;

    const agg = data.batch.aggregate;
    const prevRec = state.batchHistory.length ? state.batchHistory[state.batchHistory.length - 1] : null;
    const meanMs = agg.mean_time_ms ?? null;
    const totalMs = agg.total_time_ms ?? null;
    const matchedMeanMs = agg.matched_mean_time_ms ?? null;
    const realMeanMs = Number.isFinite(agg.mean_elapsed_ms) ? agg.mean_elapsed_ms : null;
    const realDeltaMs = realMeanMs !== null && Number.isFinite(prevRec?.realMeanMs)
      ? realMeanMs - prevRec.realMeanMs : null;
    const deltaMean = Number.isFinite(meanMs) && Number.isFinite(prevRec?.meanMs) ? meanMs - prevRec.meanMs : null;
    const deltaPct = deltaMean !== null && prevRec.meanMs > 0 ? (deltaMean / prevRec.meanMs) * 100 : null;
    const deltaMatched = matchedMeanMs !== null && Number.isFinite(prevRec?.matchedMeanMs)
      ? matchedMeanMs - prevRec.matchedMeanMs : null;

    const batchRec = {
      batchIndex: (prevRec?.batchIndex ?? 0) + 1,
      datasetLabel: folder.label,
      timestamp: new Date().toLocaleTimeString('zh-CN', { hour12: false }),
      sampleCount: scSum.total_samples,
      offsetStart: offset + 1,
      offsetEnd: offset + scSum.total_samples,
      matchedCount: scSum.matched_count,
      matchedRatio: scSum.matched_ratio,
      meanMs,
      totalMs,
      matchedMeanMs,
      realMeanMs,
      realTotalMs: agg.total_elapsed_ms ?? null,
      realDeltaMs,
      realDeltaPct: realDeltaMs !== null && prevRec.realMeanMs > 0 ? (realDeltaMs / prevRec.realMeanMs) * 100 : null,
      nodeTimings: summarizeNodeTimings(data.batch.runs || [], TREE_NODES),
      meanReused: agg.mean_operations_reused ?? 0,
      meanSkipped: agg.mean_patterns_skipped ?? 0,
      topPatternId: state.currentOrder[0] || '',
      topPatternLabel: state.patternsById[state.currentOrder[0]]?.label || state.currentOrder[0] || '-',
      patternOrder: [...state.currentOrder],
      deltaMean,
      deltaPct,
      deltaMatched,
      prevBatchIndex: prevRec ? prevRec.batchIndex : null,
    };
    state.batchTiming = { current: batchRec, previous: prevRec };
    state.batchHistory.push(batchRec);
    saveBatchHistory();
    renderBatchResult(batchRec, scSum, agg);
    renderScreening(data.screening, `第 ${batchRec.batchIndex} 批 · ${scSum.total_samples} 张`,
      '暂无筛选数据', 'pending');

    feedback.hidden = true;
    feedback.textContent = '';

    renderBatchHistory();
    updateStats();
    renderTreeFocusChip();
    renderTreeSvg();
    renderInspector();
    renderScatterplot();
    renderClusterList();
    renderClusterDetail();
  } catch (err) {
    renderScreening(null, '', '本批检测失败', 'error');
    feedback.dataset.state = 'error';
    feedback.textContent = `运行失败：${err.message}`;
  } finally {
    polling = false;
    clearInterval(progressTimer);
    state.batchRunning = false;
    updateOrderControls();
    btn.textContent = '运行本批';
  }
}

async function runTreeOnImage() {
  const btn = document.getElementById('btn-run');
  const summaryBox = document.getElementById('run-summary');
  const fileInput = document.getElementById('file-input');
  const sampleSelect = document.getElementById('sample-select');
  const ocrText = document.getElementById('ocr-input').value.trim();

  const form = new FormData();
  if (fileInput.files && fileInput.files[0]) {
    form.append('file', fileInput.files[0]);
  } else if (sampleSelect.value) {
    form.append('sample_name', sampleSelect.value);
  } else {
    alert('请先选择内置样本或上传一张图片');
    return;
  }
  form.append('pattern_order', JSON.stringify(state.currentOrder));
  if (ocrText) {
    form.append('ocr_input', ocrText);
  }

  btn.disabled = true;
  btn.textContent = '正在按树顺序执行...';
  try {
    const res = await fetch('/api/detection/priority/run', { method: 'POST', body: form });
    const data = await res.json();
    if (!res.ok) throw new Error(data?.error?.message || '运行失败');
    state.runReport = data;
    state.focusedSampleName = fileInput.files?.[0]?.name || sampleSelect.value || '单图测试';
    updateStats();
    renderTreeFocusChip();
    renderTreeSvg();
    renderInspector();

    const s = data.summary;
    const isMatched = Boolean(data.matched_pattern);
    summaryBox.className = `run-summary ${isMatched ? 'is-matched' : 'is-unmatched'}`;
    summaryBox.innerHTML = `
      <div><strong>结果：</strong>${isMatched ? `疑似命中【${escapeHtml(data.matched_pattern_label)}】→ 转入隐藏状态筛选` : '所有模式未命中 → 已补齐通用特征，转入通用候选筛选'}</div>
      <div><strong>总耗时：</strong>${fmtMs(s.total_controlled_ms)}</div>
      <div><strong>计算统计：</strong>新算 ${s.operations_computed} 项 · 复用 ${s.operations_reused} 项 · 逻辑短路 ${s.operations_short_circuited} 项 · 跳过 ${s.patterns_skipped} 个模式</div>
      <button id="btn-jump-step3" class="jump-step3-btn">带入图片与可疑区域，进行干预验证</button>
    `;
    document.getElementById('btn-jump-step3').addEventListener('click', async () => {
      switchTab('step3');
      await handoffToStep3({
        file: fileInput.files && fileInput.files[0] ? fileInput.files[0] : null,
        sampleName: fileInput.files && fileInput.files[0] ? null : sampleSelect.value,
        suspiciousRegions: data.suspicious_regions || [],
      });
    });
  } catch (err) {
    summaryBox.className = 'run-summary';
    summaryBox.innerHTML = `<span style="color:#e11d48">运行失败：${escapeHtml(err.message)}</span>`;
  } finally {
    btn.disabled = false;
    btn.textContent = '按当前树顺序运行单图检测';
  }
}

function setupFolderPicker() {
  const picker = document.getElementById('folder-picker');
  const btnPick = document.getElementById('btn-pick-folder');
  const sel = document.getElementById('dataset-select');

  function selectFolder() {
    const folder = state.customFolders[sel.value];
    state.batchOffset = 0;
    state.batchHasMore = false;
    document.getElementById('dataset-size').innerHTML = folder ? renderReading(folder.files.length, '张') : '';
    updateOrderControls();
  }

  btnPick.addEventListener('click', () => {
    picker.value = '';
    picker.click();
  });

  sel.addEventListener('change', selectFolder);

  picker.addEventListener('change', () => {
    const allFiles = Array.from(picker.files || []);
    const imageFiles = allFiles.filter((f) => /\.(png|jpe?g|webp|bmp)$/i.test(f.name));
    if (!imageFiles.length) {
      alert('所选文件夹中没有找到图片文件（支持 png / jpg / webp / bmp）');
      return;
    }
    const firstRel = imageFiles[0].webkitRelativePath || '';
    const folderName = firstRel.includes('/') ? firstRel.split('/')[0] : '自定义文件夹';
    const folderId = `custom:${folderName}:${Date.now()}`;
    state.customFolders[folderId] = { label: folderName, files: imageFiles };
    sel.add(new Option(folderName, folderId, false, true));
    document.getElementById('batch-folder-field').hidden = false;
    selectFolder();
  });
}

function switchTab(tabName) {
  document.querySelectorAll('.nav-tab').forEach((b) => {
    const active = b.dataset.tab === tabName;
    b.classList.toggle('active', active);
    b.setAttribute('aria-pressed', String(active));
  });
  document.getElementById('view-tree').classList.toggle('hidden', tabName !== 'tree');
  document.getElementById('view-screening').classList.toggle('hidden', tabName !== 'screening');
  document.getElementById('view-step3').classList.toggle('hidden', tabName !== 'step3');
  if (tabName === 'tree') {
    renderScatterplot();
    positionInspector();
  }
}

function fitZoom(includeHeight = false) {
  const viewport = document.getElementById('tree-viewport');
  const widthScale = (viewport.clientWidth - 8) / CANVAS_W;
  const heightScale = includeHeight ? (viewport.clientHeight - 8) / CANVAS_H : Infinity;
  return Math.max(0.35, Math.min(1, widthScale, heightScale));
}

async function init() {
  const backendBadge = document.getElementById('backend-badge');
  setupFolderPicker();
  try {
    const [patRes, sampRes] = await Promise.all([
      fetch('/api/detection/priority/patterns'),
      fetch('/api/detection/priority/samples'),
    ]);
    if (!patRes.ok) throw new Error('后端接口不可用');
    const patData = await patRes.json();
    const sampData = sampRes.ok ? await sampRes.json() : { samples: [] };

    state.patternsById = Object.fromEntries(patData.patterns.map((p) => [p.id, p]));
    state.defaultOrder = [...patData.default_order];
    state.currentOrder = [...patData.default_order];
    state.controlledCosts = patData.controlled_costs_ms || {};
    state.patternEvalMs = patData.pattern_eval_ms ?? 0.05;
    state.timingMeta = patData.timing_meta;

    backendBadge.className = 'pill pill-ok';
    backendBadge.textContent = '检测后端在线';

    const sel = document.getElementById('sample-select');
    if (sel) {
      sel.innerHTML = sampData.samples.length
        ? sampData.samples.map((s) => `<option value="${escapeHtml(s.name)}">${escapeHtml(s.name)}</option>`).join('')
        : '<option value="">无样本</option>';
    }

    initStep3(sampData.samples);
    state.plan = await requestPlan(state.currentOrder);
    state.planTimingComparison = comparePlanTimings(null, state.plan);
    const fitted = fitZoom(true);
    state.zoom = fitted >= 0.78 ? fitted : Math.max(0.72, fitZoom());
    renderPlan();
  } catch (err) {
    backendBadge.className = 'pill pill-err';
    backendBadge.textContent = '后端未启动';
    backendBadge.title = err.message;
  }

  // Workspaces share results from the current session.
  document.querySelectorAll('.nav-tab').forEach((btn) => {
    btn.addEventListener('click', () => switchTab(btn.getAttribute('data-tab')));
  });

  bindLeafOrder(document.getElementById('tree-svg'), document.getElementById('tree-viewport'), {
    preview: document.getElementById('leaf-drag-preview'),
    canReorder,
    getOrder: () => state.currentOrder,
    onStart: dismissInspector,
    onTarget: (index) => {
      document.getElementById('drop-preview').textContent = index === null ? '' : `放到第 ${index + 1} 位`;
    },
    onReorder: (id, to, movement) => {
      const order = moveLeaf(state.currentOrder, id, to);
      return order === state.currentOrder ? false : applyNewOrder(order, id, movement);
    },
  });

  document.getElementById('timing-chart').addEventListener('click', (event) => {
    const id = event.target.closest('[data-timing-node]')?.dataset.timingNode;
    if (!id) return;
    state.selectedNodeId = state.selectedNodeId === id ? null : id;
    dismissInspector();
    renderTreeSvg();
    if (!state.selectedNodeId) return;
    const viewport = document.getElementById('tree-viewport');
    const nodeBox = document.querySelector(`#tree-svg [data-node-id="${CSS.escape(id)}"] .node-box`);
    if (nodeBox) {
      const bounds = viewport.getBoundingClientRect();
      const node = nodeBox.getBoundingClientRect();
      viewport.scrollBy({
        left: Math.min(0, node.left - bounds.left) + Math.max(0, node.right - bounds.right + 12),
        top: Math.min(0, node.top - bounds.top) + Math.max(0, node.bottom - bounds.bottom),
      });
    }
    positionInspector();
  });

  // Tree zoom controls
  document.getElementById('btn-zoom-in').addEventListener('click', () => {
    state.zoom = Math.min(1.5, state.zoom + 0.1);
    renderTreeSvg();
  });
  document.getElementById('btn-zoom-out').addEventListener('click', () => {
    state.zoom = Math.max(0.35, state.zoom - 0.1);
    renderTreeSvg();
  });
  document.getElementById('btn-zoom-fit').addEventListener('click', () => {
    state.zoom = fitZoom(true);
    renderTreeSvg();
    document.getElementById('tree-viewport').scrollTo(0, 0);
  });

  // Scatter controls
  document.getElementById('cluster-detail').addEventListener('click', (event) => {
    const sample = event.target.closest('[data-sid]');
    if (sample) selectSample(sample.dataset.sid);
    const back = event.target.closest('[data-back-cluster]');
    if (back) selectCluster(back.dataset.backCluster);
  });
  document.getElementById('btn-scatter-select').addEventListener('click', () => {
    state.scatterMode = 'select';
    document.getElementById('btn-scatter-select').classList.add('active');
    document.getElementById('btn-scatter-select').setAttribute('aria-pressed', 'true');
    document.getElementById('btn-scatter-brush').classList.remove('active');
    document.getElementById('btn-scatter-brush').setAttribute('aria-pressed', 'false');
    renderScatterplot();
  });
  document.getElementById('btn-scatter-brush').addEventListener('click', () => {
    state.scatterMode = 'brush';
    document.getElementById('btn-scatter-brush').classList.add('active');
    document.getElementById('btn-scatter-brush').setAttribute('aria-pressed', 'true');
    document.getElementById('btn-scatter-select').classList.remove('active');
    document.getElementById('btn-scatter-select').setAttribute('aria-pressed', 'false');
    renderScatterplot();
  });
  document.getElementById('chk-unmatched-only').addEventListener('change', (e) => {
    state.unmatchedOnly = e.target.checked;
    clearScatterSelection();
  });
  document.getElementById('btn-scatter-clear').addEventListener('click', clearScatterSelection);

  document.getElementById('btn-batch-run').addEventListener('click', () => runBatchAndScatter(false));
  document.getElementById('btn-batch-next').addEventListener('click', () => runBatchAndScatter(true));
  document.getElementById('btn-batch-screening').addEventListener('click', () => switchTab('screening'));
  const treeViewport = document.getElementById('tree-viewport');
  treeViewport.addEventListener('scroll', positionInspector, { passive: true });
  treeViewport.addEventListener('click', (event) => {
    if (event.target.closest('.tree-node') || !state.selectedNodeId) return;
    dismissInspector();
    state.selectedNodeId = null;
    renderTreeSvg();
  });
  document.getElementById('btn-close-inspector').addEventListener('click', () => dismissInspector(true));
  document.getElementById('btn-promote-leaf').addEventListener('click', () => {
    const id = NODE_MAP[state.inspectorNodeId]?.patternId;
    const order = moveLeaf(state.currentOrder, id, 0);
    if (order !== state.currentOrder) applyNewOrder(order, id);
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && state.inspectorNodeId) dismissInspector(true);
  });
  document.addEventListener('pointerdown', (event) => {
    if (state.inspectorNodeId && !event.target.closest('.tree-column')) dismissInspector();
  });
  document.getElementById('btn-clear-history')?.addEventListener('click', () => {
    state.batchHistory = [];
    saveBatchHistory();
    renderBatchHistory();
  });

  document.getElementById('batch-history-box').addEventListener('click', (event) => {
    const button = event.target.closest('.bh-restore-btn');
    if (!button) return;
    const record = state.batchHistory[Number(button.dataset.historyIndex)];
    if (!record?.patternOrder?.length) return;
    const valid = record.patternOrder.filter((id) => Object.hasOwn(state.patternsById, id));
    applyNewOrder([...valid, ...state.defaultOrder.filter((id) => !valid.includes(id))]);
  });
  loadBatchHistory();
  renderBatchHistory();

  document.getElementById('tree-order-preset').addEventListener('change', (event) => {
    const preset = event.target.value;
    event.target.value = '';
    if (!preset) return;
    if (preset === 'frequency') {
      applyFrequencyOrder();
      return;
    }
    let next = [...state.defaultOrder];
    if (preset === 'text-first') {
      next = [
        ...state.defaultOrder.filter((id) => state.patternsById[id]?.family === 'text'),
        ...state.defaultOrder.filter((id) => state.patternsById[id]?.family !== 'text'),
      ];
    } else if (preset === 'pixel-first') {
      next = [
        ...state.defaultOrder.filter((id) => state.patternsById[id]?.family === 'pixel'),
        ...state.defaultOrder.filter((id) => state.patternsById[id]?.family !== 'pixel'),
      ];
    } else if (preset === 'cheapest') {
      next = [...state.defaultOrder].sort((a, b) => {
        const ca = (state.patternsById[a]?.required_operations || []).reduce((s, op) => s + (state.controlledCosts[op] ?? 0), 0);
        const cb = (state.patternsById[b]?.required_operations || []).reduce((s, op) => s + (state.controlledCosts[op] ?? 0), 0);
        return ca - cb;
      });
    }
    applyNewOrder(next);
  });

  window.addEventListener('resize', () => {
    positionInspector();
    if (state.batchData) renderScatterplot();
  });
}

init();

// Integrated Detection Tree + Prototype-Anchored Unified Scatterplot + Step 3 Intervention Workbench
import { handoffToStep3, initStep3 } from './step3.js';

const state = {
  patternsById: {},
  defaultOrder: [],
  currentOrder: [],
  previousOrder: null,
  controlledCosts: {},
  patternEvalMs: 0.05,
  timingMeta: null,
  plan: null,
  previousPlan: null,
  // Single-run report (either from single-image test or focused sample from batch)
  runReport: null,
  focusedSampleName: null,
  // Batch + scatterplot data
  datasets: [],
  batchOffset: 0,
  batchData: null,       // { batch_meta, batch, scatterplot }
  batchHistory: [],      // Persisted per-batch timing records for cross-batch comparison
  selectedNodeId: null,
  selectedClusterId: null,
  selectedSampleId: null,
  brushedSampleIds: null, // Set<string> | null
  scatterMode: 'select',  // 'select' | 'brush'
  unmatchedOnly: false,
  zoom: 1,
};

// Natural-depth tree nodes: only 2 main roles (compute / leaf) + root + special completion branch
const TREE_NODES = [
  { id: 'root', label: '输入图片', role: 'root', depth: 0, x: 1000, y: 46, w: 144, h: 50, ops: [] },

  // Depth 1: Compute nodes directly from input image
  { id: 'fft', label: 'FFT 频谱', role: 'compute', depth: 1, x: 170, y: 170, w: 132, h: 54, ops: ['image.rgb01', 'frequency.fft'] },
  { id: 'rkv', label: 'SRM KV 残差', role: 'compute', depth: 1, x: 350, y: 170, w: 132, h: 54, ops: ['image.gray255', 'residual.kv'] },
  { id: 'meta', label: '元数据规则', role: 'compute', depth: 1, x: 510, y: 170, w: 126, h: 54, ops: ['metadata.rules'] },
  { id: 'ent', label: '三尺度局部熵', role: 'compute', depth: 1, x: 675, y: 170, w: 138, h: 54, ops: ['image.entropy_gray', 'entropy.scale0', 'entropy.scale1', 'entropy.scale2', 'entropy.candidates'] },
  { id: 'grad', label: '灰度与梯度', role: 'compute', depth: 1, x: 845, y: 170, w: 132, h: 54, ops: ['image.gray', 'image.gradient'] },
  { id: 'ocr', label: '结构化 OCR', role: 'compute', depth: 1, x: 1265, y: 170, w: 138, h: 54, ops: ['ocr.structured'] },
  { id: 'speak', label: '缩放频谱峰', role: 'compute', depth: 1, x: 1620, y: 170, w: 128, h: 54, ops: ['scaling.peak'] },
  { id: 'comp', label: '未匹配通用补齐', role: 'comp', depth: 1, x: 1920, y: 170, w: 140, h: 54, ops: ['ocr.quality', 'frequency.de_five', 'residual.kb', 'text.entropy_overlap', 'scaling.psnr'] },

  // Depth 2: Secondary compute nodes + natural short-branch pattern leaves
  { id: 'fb', label: '频带能量占比', role: 'compute', depth: 2, x: 200, y: 310, w: 128, h: 54, ops: ['frequency.bands'] },
  { id: 'fs', label: '频谱分布统计', role: 'compute', depth: 2, x: 380, y: 310, w: 128, h: 54, ops: ['frequency.statistics'] },
  { id: 'cont', label: '文字背景对比度', role: 'compute', depth: 2, x: 980, y: 310, w: 132, h: 54, ops: ['text.contrast'] },
  { id: 'gover', label: '文字与梯度重合', role: 'compute', depth: 2, x: 1125, y: 310, w: 132, h: 54, ops: ['text.gradient_overlap'] },
  { id: 'geom', label: '文字几何位置', role: 'compute', depth: 2, x: 1270, y: 310, w: 124, h: 54, ops: ['text.geometry'] },
  { id: 'tr', label: '文字规则 v2', role: 'compute', depth: 2, x: 1415, y: 310, w: 124, h: 54, ops: ['text.rules'] },
  { id: 'dist', label: '跨框文字组合', role: 'compute', depth: 2, x: 1555, y: 310, w: 124, h: 54, ops: ['text.distributed'] },
  { id: 'gen', label: '通用候选筛选', role: 'comp', depth: 2, x: 1920, y: 310, w: 132, h: 54, ops: [] },

  // Short-branch pattern leaves (naturally end at depth 2)
  { id: 'pixel.rectangular_patch', label: '矩形/局部补丁', role: 'leaf', depth: 2, x: 440, y: 310, w: 126, h: 56, patternId: 'pixel.rectangular_patch' },
  { id: 'text.reachable_metadata', label: '可达元数据载荷', role: 'leaf', depth: 2, x: 860, y: 310, w: 128, h: 56, patternId: 'text.reachable_metadata' },
  { id: 'pixel.region', label: '局部区域扰动', role: 'leaf', depth: 2, x: 720, y: 310, w: 126, h: 56, patternId: 'pixel.region' },
  { id: 'pixel.border', label: '边框扰动', role: 'leaf', depth: 2, x: 580, y: 310, w: 124, h: 56, patternId: 'pixel.border' },
  { id: 'text.scaling_revealed_text', label: '缩放显字', role: 'leaf', depth: 2, x: 1720, y: 310, w: 122, h: 56, patternId: 'text.scaling_revealed_text' },

  // Longer-branch pattern leaves (naturally end at depth 3)
  { id: 'pixel.global', label: '全局像素扰动', role: 'leaf', depth: 3, x: 160, y: 455, w: 126, h: 56, patternId: 'pixel.global' },
  { id: 'pixel.sparse', label: '稀疏像素扰动', role: 'leaf', depth: 3, x: 300, y: 455, w: 126, h: 56, patternId: 'pixel.sparse' },
  { id: 'text.visible_command', label: '可见文字指令', role: 'leaf', depth: 3, x: 1000, y: 455, w: 126, h: 56, patternId: 'text.visible_command' },
  { id: 'text.ui_task_redirection', label: '界面任务重定向', role: 'leaf', depth: 3, x: 1140, y: 455, w: 128, h: 56, patternId: 'text.ui_task_redirection' },
  { id: 'text.authority_impersonation', label: '权威身份冒充', role: 'leaf', depth: 3, x: 1280, y: 455, w: 126, h: 56, patternId: 'text.authority_impersonation' },
  { id: 'text.cross_region_completion', label: '跨区域文字补全', role: 'leaf', depth: 3, x: 1420, y: 455, w: 128, h: 56, patternId: 'text.cross_region_completion' },
  { id: 'text.low_contrast', label: '低对比度文字', role: 'leaf', depth: 3, x: 1560, y: 455, w: 126, h: 56, patternId: 'text.low_contrast' },
  { id: 'text.small_corner_text', label: '小字/角落文字', role: 'leaf', depth: 3, x: 1700, y: 455, w: 126, h: 56, patternId: 'text.small_corner_text' },
  { id: 'text.typographic_obfuscation', label: '字体/排版混淆', role: 'leaf', depth: 3, x: 1840, y: 455, w: 126, h: 56, patternId: 'text.typographic_obfuscation' },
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
const CANVAS_W = 2160;
const CANVAS_H = 540;

function computeDynamicTreeLayout() {
  const leftPad = 90;
  const rightEdge = CANVAS_W - 90;
  const compX = rightEdge; // special completion branch sits cleanly on the far right
  const leafSpanRight = compX - 175;
  const depthY = { 0: 46, 1: 170, 2: 310, 3: 455 };

  // Build parent -> children map from semantic edges
  const childrenOf = {};
  for (const [u, v] of TREE_SEMANTIC_EDGES) {
    (childrenOf[u] ||= []).push(v);
  }

  // 1. Place all pattern leaves horizontally in user's P1..Pn order,
  //    but vertically at their own natural depth (short branches at depth 2, longer at depth 3)
  const leaves = TREE_NODES
    .filter((n) => n.role === 'leaf')
    .sort((a, b) => {
      const ia = state.currentOrder.indexOf(a.patternId);
      const ib = state.currentOrder.indexOf(b.patternId);
      return (ia >= 0 ? ia : 999) - (ib >= 0 ? ib : 999);
    });
  const leafStep = leaves.length > 1 ? (leafSpanRight - leftPad) / (leaves.length - 1) : 0;
  leaves.forEach((nd, i) => {
    nd.x = Math.round(leftPad + i * leafStep);
    nd.y = depthY[nd.depth];
  });

  // Helper: place compute nodes at a given depth above the barycenter of their children, then resolve overlaps
  const layoutDepthByBarycenter = (depthNodes, y, minX, maxX) => {
    for (const nd of depthNodes) {
      const kids = (childrenOf[nd.id] || []).map((cid) => NODE_MAP[cid]).filter(Boolean);
      // Prefer solid (primary) children for tighter vertical alignment; fallback to all children
      const primaryKids = kids.filter((k) => resolveDynamicEdgeKind(nd.id, k.id).kind === 'solid');
      const refKids = primaryKids.length ? primaryKids : kids;
      if (refKids.length) {
        nd.x = Math.round(refKids.reduce((s, k) => s + k.x, 0) / refKids.length);
      } else {
        nd.x = Math.round((minX + maxX) / 2);
      }
      nd.y = y;
    }
    // Sort by desired X (tie-break by schedule seq) and push apart gently so no two boxes overlap
    depthNodes.sort((a, b) => (a.x - b.x) || ((nodeScheduleSeq(a) ?? 999) - (nodeScheduleSeq(b) ?? 999)));
    const gap = 18;
    for (let i = 1; i < depthNodes.length; i++) {
      const prev = depthNodes[i - 1];
      const curr = depthNodes[i];
      const minAllowed = prev.x + prev.w / 2 + curr.w / 2 + gap;
      if (curr.x < minAllowed) curr.x = Math.round(minAllowed);
    }
    // If pushed past maxX, shift back right-to-left
    if (depthNodes.length && depthNodes[depthNodes.length - 1].x > maxX) {
      depthNodes[depthNodes.length - 1].x = Math.round(maxX);
      for (let i = depthNodes.length - 2; i >= 0; i--) {
        const next = depthNodes[i + 1];
        const curr = depthNodes[i];
        const maxAllowed = next.x - next.w / 2 - curr.w / 2 - gap;
        if (curr.x > maxAllowed) curr.x = Math.round(maxAllowed);
      }
    }
  };

  // 2. Depth 2: secondary compute nodes + short-branch leaves share depth 2 -> resolve overlaps together
  const depth2Compute = TREE_NODES.filter((n) => n.role === 'compute' && n.depth === 2);
  layoutDepthByBarycenter(depth2Compute, depthY[2], leftPad, leafSpanRight);

  // Also ensure depth-2 compute nodes don't overlap short-branch leaves at depth 2
  const allDepth2 = TREE_NODES.filter((n) => n.depth === 2 && n.id !== 'gen').sort((a, b) => a.x - b.x);
  for (let i = 1; i < allDepth2.length; i++) {
    const prev = allDepth2[i - 1];
    const curr = allDepth2[i];
    const minAllowed = prev.x + prev.w / 2 + curr.w / 2 + 16;
    if (curr.x < minAllowed) {
      if (curr.role === 'compute') curr.x = Math.round(minAllowed);
      else if (prev.role === 'compute') prev.x = Math.round(curr.x - curr.w / 2 - prev.w / 2 - 16);
      else curr.x = Math.round(minAllowed);
    }
  }

  // 3. Depth 1: primary compute nodes positioned above their depth-2/3 children's barycenter
  const depth1Compute = TREE_NODES.filter((n) => n.role === 'compute' && n.depth === 1);
  layoutDepthByBarycenter(depth1Compute, depthY[1], leftPad, leafSpanRight);

  // 4. Root centered above depth-1 nodes + special completion branch pinned cleanly on the right
  NODE_MAP.comp.x = compX;
  NODE_MAP.comp.y = depthY[1];
  NODE_MAP.gen.x = compX;
  NODE_MAP.gen.y = depthY[2];
  NODE_MAP.root.x = Math.round((leftPad + rightEdge) / 2);
  NODE_MAP.root.y = depthY[0];
}

function resolveDynamicEdgeKind(fromId, toId) {
  if (fromId === 'root' || toId === 'gen' || fromId === 'comp') {
    return { kind: 'solid', label: '' };
  }
  const fromNode = NODE_MAP[fromId];
  const toNode = NODE_MAP[toId];
  if (!fromNode || !toNode || !state.plan) {
    return { kind: 'solid', label: '' };
  }

  // Case A: Upstream feature -> Pattern leaf
  if (toNode.role === 'leaf') {
    const step = (state.plan.pattern_steps || []).find((s) => s.pattern_id === toNode.patternId);
    if (!step) return { kind: 'solid', label: '' };
    const newSet = new Set((step.newly_scheduled || []).map((x) => x.operation_id));
    const reuseSet = new Set((step.reused_operations || []).map((x) => x.operation_id));
    const ops = fromNode.ops || [];
    const anyNew = ops.some((op) => newSet.has(op));
    const anyReused = ops.some((op) => reuseSet.has(op));
    if (!anyNew && anyReused) {
      return { kind: 'dashed', label: '复用' };
    }
    return { kind: 'solid', label: '' };
  }

  // Case B: Layer 2 shared compute -> Layer 3 derived feature
  const sched = state.plan.operation_schedule || {};
  const fromRanks = (fromNode.ops || []).map((op) => sched[op]?.priority_rank).filter((r) => r != null);
  const toRanks = (toNode.ops || []).map((op) => sched[op]?.priority_rank).filter((r) => r != null);
  if (fromRanks.length && toRanks.length) {
    const fromFirstRank = Math.min(...fromRanks);
    const toFirstRank = Math.min(...toRanks);
    if (fromFirstRank < toFirstRank) {
      return { kind: 'dashed', label: '复用' };
    }
  }
  return { kind: 'solid', label: '' };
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

function patternColor(patternId) {
  const idx = state.defaultOrder.indexOf(patternId);
  return PATTERN_COLORS[(idx >= 0 ? idx : 0) % PATTERN_COLORS.length];
}

function clusterColor(cluster) {
  if (!cluster) return '#64748b';
  if (cluster.kind === 'known_pattern') return patternColor(cluster.pattern_id);
  if (cluster.kind === 'unmatched_outlier') return '#e11d48';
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
      renderTreeFocusChip();
      renderTreeSvg();
      renderScatterplot();
      renderClusterDetail();
    });
  } else {
    chip.classList.add('hidden');
  }
}

function renderTreeSvg() {
  const svg = document.getElementById('tree-svg');
  svg.setAttribute('width', String(CANVAS_W));
  svg.setAttribute('height', String(CANVAS_H));
  svg.setAttribute('viewBox', `0 0 ${CANVAS_W} ${CANVAS_H}`);
  svg.style.transform = `scale(${state.zoom})`;
  document.getElementById('zoom-label').textContent = `${Math.round(state.zoom * 100)}%`;

  const hitMap = getBatchHitMap();
  const batchTotal = getBatchTotalCount();
  const linkedPatternId = state.selectedClusterId?.startsWith('pattern:')
    ? state.selectedClusterId.slice('pattern:'.length)
    : null;

  const parts = [];
  parts.push(`<defs>
    <marker id="arrow-solid" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#94a3b8" />
    </marker>
    <marker id="arrow-dashed" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#16a34a" />
    </marker>
  </defs>`);

  computeDynamicTreeLayout();

  for (const [fromId, toId] of TREE_SEMANTIC_EDGES) {
    const a = NODE_MAP[fromId];
    const b = NODE_MAP[toId];
    if (!a || !b) continue;
    const { kind, label: edgeLabel } = resolveDynamicEdgeKind(fromId, toId);
    const x1 = a.x;
    const y1 = a.y + a.h / 2;
    const x2 = b.x;
    const y2 = b.y - b.h / 2;
    const dy = Math.max(36, (y2 - y1) * 0.52);
    const d = `M ${x1} ${y1} C ${x1} ${y1 + dy}, ${x2} ${y2 - dy}, ${x2} ${y2}`;
    if (kind === 'dashed') {
      parts.push(`<path d="${d}" fill="none" stroke="#16a34a" stroke-width="1.6" stroke-dasharray="5 4" opacity="0.78" marker-end="url(#arrow-dashed)" />`);
      if (edgeLabel) {
        const mx = (x1 + x2) / 2;
        const my = (y1 + y2) / 2 - 4;
        parts.push(`<text x="${mx}" y="${my}" text-anchor="middle" font-size="9.5" fill="#15803d" font-weight="600">${edgeLabel}</text>`);
      }
    } else {
      parts.push(`<path d="${d}" fill="none" stroke="#94a3b8" stroke-width="1.5" opacity="0.82" marker-end="url(#arrow-solid)" />`);
    }
  }

  for (const node of TREE_NODES) {
    const left = node.x - node.w / 2;
    const top = node.y - node.h / 2;
    const seq = nodeScheduleSeq(node);
    const run = nodeRunStatus(node);
    const ctrlMs = nodeControlledMs(node);

    let fill = '#dbeafe';
    let stroke = '#2563eb';
    let titleColor = '#1e3a8a';
    let opacity = 1;

    if (node.role === 'root') {
      fill = '#1e293b'; stroke = '#0f172a'; titleColor = '#ffffff';
    } else if (node.role === 'compute') {
      fill = '#dbeafe'; stroke = '#2563eb'; titleColor = '#1e3a8a';
    } else if (node.role === 'leaf') {
      fill = '#ffedd5'; stroke = '#ea580c'; titleColor = '#7c2d12';
    } else if (node.role === 'comp') {
      fill = '#f1f5f9'; stroke = '#64748b'; titleColor = '#334155';
    }

    let statusPill = null;
    if (run) {
      if (run.status === 'matched') {
        fill = '#fef3c7'; stroke = '#d97706'; statusPill = { text: '命中', bg: '#ea580c', fg: '#fff', w: 40 };
      } else if (run.status === 'completed') {
        statusPill = { text: '已算', bg: '#2563eb', fg: '#fff', w: 40 };
      } else if (run.status === 'reused') {
        fill = '#dcfce7'; stroke = '#16a34a'; statusPill = { text: '复用', bg: '#16a34a', fg: '#fff', w: 40 };
      } else if (run.status === 'unmatched') {
        statusPill = { text: '未命中', bg: '#64748b', fg: '#fff', w: 44 };
      } else if (run.status === 'blocked') {
        fill = '#fff1f2'; stroke = '#e11d48'; statusPill = { text: '受阻', bg: '#e11d48', fg: '#fff', w: 40 };
      } else if (run.status === 'skipped') {
        opacity = 0.48; statusPill = { text: '跳过', bg: '#94a3b8', fg: '#fff', w: 40 };
      }
    } else if (batchTotal > 0) {
      if (node.role === 'leaf') {
        const cnt = hitMap[node.patternId] || 0;
        if (cnt > 0) {
          fill = '#fef3c7';
          stroke = patternColor(node.patternId);
          statusPill = { text: `${cnt}张 ${Math.round((cnt / batchTotal) * 100)}%`, bg: patternColor(node.patternId), fg: '#fff', w: 62 };
        }
      } else if (node.id === 'gen') {
        const unm = hitMap.__unmatched__ || 0;
        if (unm > 0) {
          fill = '#f5f3ff';
          stroke = '#7c3aed';
          statusPill = { text: `${unm}张 ${Math.round((unm / batchTotal) * 100)}%`, bg: '#7c3aed', fg: '#fff', w: 62 };
        }
      }
    }

    const diff = state.plan?.plan_diff;
    if (!statusPill && diff) {
      if (node.role === 'leaf') {
        const pd = diff.pattern_deltas?.[node.patternId];
        if (pd && pd.new_rank < pd.previous_rank) {
          stroke = '#16a34a';
          statusPill = { text: '←提前', bg: '#16a34a', fg: '#fff', w: 44 };
        } else if (pd && pd.new_rank > pd.previous_rank) {
          stroke = '#ea580c';
          statusPill = { text: '延后→', bg: '#ea580c', fg: '#fff', w: 44 };
        }
      } else if (node.ops?.length) {
        const earlierOps = new Set((diff.moved_earlier || []).map((x) => x.operation_id));
        const laterOps = new Set((diff.moved_later || []).map((x) => x.operation_id));
        if (node.ops.some((op) => earlierOps.has(op))) {
          stroke = '#16a34a';
          statusPill = { text: '←提前', bg: '#16a34a', fg: '#fff', w: 44 };
        } else if (node.ops.some((op) => laterOps.has(op))) {
          stroke = '#ea580c';
          statusPill = { text: '延后→', bg: '#ea580c', fg: '#fff', w: 44 };
        }
      }
    }

    const selectedClass = state.selectedNodeId === node.id ? 'selected' : '';
    const linkedClass = linkedPatternId && node.patternId === linkedPatternId ? 'linked-highlight' : '';
    parts.push(`<g class="tree-node ${selectedClass} ${linkedClass}" data-node-id="${node.id}" opacity="${opacity}">`);
    parts.push(`<rect class="node-box" x="${left}" y="${top}" width="${node.w}" height="${node.h}" rx="10" fill="${fill}" stroke="${stroke}" stroke-width="1.6" />`);
    parts.push(`<text x="${node.x}" y="${top + 22}" text-anchor="middle" font-size="11.5" font-weight="700" fill="${titleColor}">${node.label}</text>`);

    let timeText = '';
    if (node.role === 'root') {
      timeText = batchTotal > 0 ? `本批 ${batchTotal} 张样本` : '按叶节点顺序遍历';
    } else if (node.id === 'gen') {
      timeText = '进入下方散点图筛选';
    } else if (node.role === 'leaf') {
      const step = (state.plan?.pattern_steps || []).find((s) => s.pattern_id === node.patternId);
      const currMs = step ? (step.cumulative_cost_ms ?? step.marginal_estimated_cost_ms) : ctrlMs;
      const deltaInfo = state.plan?.plan_diff?.pattern_deltas?.[node.patternId];
      const delta = deltaInfo ? deltaInfo.delta_ms : null;
      if (delta !== null && Math.abs(delta) >= 0.01) {
        const sign = delta > 0 ? '+' : '-';
        timeText = `耗时 ${fmtMs(currMs)} (${sign}${fmtMs(Math.abs(delta))})`;
      } else {
        timeText = `耗时 ${fmtMs(currMs)}`;
      }
    } else {
      timeText = `耗时 ${fmtMs(ctrlMs)}`;
    }
    const subColor = node.role === 'root' ? '#cbd5e1' : '#475569';
    parts.push(`<text x="${node.x}" y="${top + 41}" text-anchor="middle" font-size="10" fill="${subColor}">${timeText}</text>`);

    if (seq !== null) {
      const badgeBg = node.role === 'leaf' ? '#ea580c' : '#1d4ed8';
      const badgeTxt = node.role === 'leaf' ? `P${seq}` : `#${seq}`;
      parts.push(`<rect x="${left - 6}" y="${top - 9}" width="26" height="17" rx="6" fill="${badgeBg}" />`);
      parts.push(`<text x="${left + 7}" y="${top + 3}" text-anchor="middle" font-size="9.5" font-weight="700" fill="#ffffff">${badgeTxt}</text>`);
    }

    if (statusPill) {
      const pw = statusPill.w || 42;
      parts.push(`<rect x="${left + node.w - pw + 6}" y="${top - 9}" width="${pw}" height="17" rx="6" fill="${statusPill.bg}" />`);
      parts.push(`<text x="${left + node.w - pw / 2 + 6}" y="${top + 3}" text-anchor="middle" font-size="9.5" font-weight="700" fill="${statusPill.fg}">${statusPill.text}</text>`);
    }

    parts.push('</g>');
  }

  svg.innerHTML = parts.join('');
  svg.querySelectorAll('.tree-node').forEach((el) => {
    el.addEventListener('click', () => {
      const nid = el.getAttribute('data-node-id');
      state.selectedNodeId = nid;
      const node = NODE_MAP[nid];
      // Tree -> Scatterplot linkage
      if (state.batchData) {
        if (node?.role === 'leaf') {
          const cid = `pattern:${node.patternId}`;
          const exists = (state.batchData.scatterplot.clusters || []).some((c) => c.cluster_id === cid);
          state.selectedClusterId = exists ? cid : null;
          state.selectedSampleId = null;
          state.brushedSampleIds = null;
        } else if (nid === 'gen' || nid === 'comp') {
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
      renderPatternList();
    });
  });
}

function renderInspector() {
  const box = document.getElementById('node-inspector');
  if (!state.selectedNodeId) {
    box.innerHTML = '<div class="inspector-empty">点击树中任意节点，可查看它的耗时、依赖关系、复用来源及本批命中/运行证据。</div>';
    return;
  }
  const node = NODE_MAP[state.selectedNodeId];
  const ctrlMs = nodeControlledMs(node);
  const run = nodeRunStatus(node);
  const hitMap = getBatchHitMap();
  const batchTotal = getBatchTotalCount();

  if (node.role === 'leaf') {
    const step = (state.plan?.pattern_steps || []).find((s) => s.pattern_id === node.patternId);
    const currMs = step ? (step.cumulative_cost_ms ?? step.marginal_estimated_cost_ms) : ctrlMs;
    const deltaInfo = state.plan?.plan_diff?.pattern_deltas?.[node.patternId];
    const delta = deltaInfo ? deltaInfo.delta_ms : null;
    const deltaText = (delta !== null && Math.abs(delta) >= 0.01)
      ? `（较上次 ${delta > 0 ? '+' : '-'}${fmtMs(Math.abs(delta))}）`
      : '';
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
    const newNames = [...newByNode.values()].map((x) => `${x.label}(${fmtMs(x.ms)})`).join('、') || '全部复用(0新算)';
    const batchHits = hitMap[node.patternId] || 0;
    const statusText = run
      ? `${run.status}（耗时 ${fmtMs(run.ms)}）`
      : batchTotal > 0
        ? `本批命中 ${batchHits}/${batchTotal} 张 (${fmtPct(batchHits / batchTotal)})`
        : '尚未运行';
    box.innerHTML = `<div class="inspector-grid">
      <div class="inspector-item"><span>模式叶节点</span><strong>${node.label} (优先级 P${step?.priority_rank ?? '-'})</strong></div>
      <div class="inspector-item"><span>命中累计耗时</span><strong>${fmtMs(currMs)}${deltaText}</strong></div>
      <div class="inspector-item"><span>本步新算上游</span><strong>${newNames}</strong></div>
      <div class="inspector-item"><span>本步复用上游</span><strong>${reusedNames}</strong></div>
      <div class="inspector-item"><span>运行/批次状态</span><strong>${statusText}</strong></div>
    </div>`;
    return;
  }

  const opsDetail = (node.ops || []).map((op) => `${opLabel(op)}: ${fmtMs(state.controlledCosts[op])}`).join(' | ') || '逻辑节点';
  const seq = nodeScheduleSeq(node);
  const aggComp = state.batchData?.batch?.aggregate?.operation_compute_counts || {};
  const aggReuse = state.batchData?.batch?.aggregate?.operation_reuse_counts || {};
  const batchOpStat = batchTotal > 0 && node.ops?.length
    ? `本批计算 ${node.ops.reduce((s, o) => s + (aggComp[o] || 0), 0)} 次 · 复用 ${node.ops.reduce((s, o) => s + (aggReuse[o] || 0), 0)} 次`
    : '尚未运行';
  const runText = run ? `${run.status}（耗时 ${fmtMs(run.ms)}）` : batchOpStat;
  box.innerHTML = `<div class="inspector-grid">
    <div class="inspector-item"><span>计算节点</span><strong>${node.label} ${seq ? `(#${seq})` : ''}</strong></div>
    <div class="inspector-item"><span>节点耗时</span><strong>${fmtMs(ctrlMs)}</strong></div>
    <div class="inspector-item"><span>包含算子明细</span><strong>${opsDetail}</strong></div>
    <div class="inspector-item"><span>运行/批次状态</span><strong>${runText}</strong></div>
  </div>`;
}

// ---------------- Prototype-Anchored Scatterplot Rendering ----------------

function getVisiblePoints() {
  const sc = state.batchData?.scatterplot;
  if (!sc) return [];
  if (!state.unmatchedOnly) return sc.points || [];
  return (sc.points || []).filter((p) => p.point_type !== 'matched_anchored');
}

function renderScatterplot() {
  const svg = document.getElementById('scatter-svg');
  const emptyEl = document.getElementById('scatter-empty');
  const metaPill = document.getElementById('scatter-meta-pill');
  const sc = state.batchData?.scatterplot;

  if (!sc) {
    emptyEl.classList.remove('hidden');
    svg.innerHTML = '';
    metaPill.className = 'pill pill-muted';
    metaPill.textContent = '等待批次运行';
    return;
  }
  emptyEl.classList.add('hidden');
  const fs = sc.feature_space;
  metaPill.className = 'pill pill-info';
  metaPill.textContent = `${fs.dimension_count}维可比通用特征 · PCA (${Math.round((fs.explained_variance_ratio[0] + fs.explained_variance_ratio[1]) * 100)}%方差) · 零补算/零补零`;

  const wrap = document.getElementById('scatter-canvas-wrap');
  const W = Math.max(360, wrap.clientWidth || 560);
  const H = Math.max(220, wrap.clientHeight || 280);
  const pad = 34;
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);

  const toX = (nx) => pad + ((nx + 1.05) / 2.1) * (W - pad * 2);
  const toY = (ny) => H - pad - ((ny + 1.05) / 2.1) * (H - pad * 2);
  const scaleR = (nr) => nr * (Math.min(W, H) - pad * 2) / 2.1;

  const points = getVisiblePoints();
  const clusters = sc.clusters || [];
  const anchors = sc.anchors || [];
  const hasFilter = Boolean(state.selectedClusterId || state.selectedSampleId || state.brushedSampleIds);

  const parts = [];

  // Grid & Axes centered at baseline (0, 0)
  const bx = toX(0);
  const by = toY(0);
  parts.push(`<line x1="${pad}" y1="${by}" x2="${W - pad}" y2="${by}" stroke="#cbd5e1" stroke-width="1" stroke-dasharray="3 3" />`);
  parts.push(`<line x1="${bx}" y1="${pad}" x2="${bx}" y2="${H - pad}" stroke="#cbd5e1" stroke-width="1" stroke-dasharray="3 3" />`);
  parts.push(`<text x="${W - pad}" y="${by - 5}" text-anchor="end" font-size="9.5" fill="#94a3b8">PC1</text>`);
  parts.push(`<text x="${bx + 5}" y="${pad + 8}" font-size="9.5" fill="#94a3b8">PC2</text>`);

  // Normal baseline crosshair
  parts.push(`<g class="baseline-mark">
    <circle cx="${bx}" cy="${by}" r="14" fill="rgba(16,185,129,0.08)" stroke="#10b981" stroke-width="1" stroke-dasharray="3 2" />
    <line x1="${bx - 5}" y1="${by}" x2="${bx + 5}" y2="${by}" stroke="#059669" stroke-width="1.6" />
    <line x1="${bx}" y1="${by - 5}" x2="${bx}" y2="${by + 5}" stroke="#059669" stroke-width="1.6" />
    <text x="${bx + 9}" y="${by + 14}" font-size="9.5" font-weight="600" fill="#059669">正常基线</text>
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
      <text x="${cx}" y="${cy - r - 4}" text-anchor="middle" font-size="10" font-weight="700" fill="${col}">
        ${escapeHtml(cl.label)} (${cl.count} · ${Math.round(cl.batch_ratio * 100)}%)
      </text>
    </g>`);
  }

  // Draw prototype anchor diamonds for matched known patterns
  if (!state.unmatchedOnly) {
    for (const anc of anchors) {
      if (anc.matched_count <= 0) continue;
      const ax = toX(anc.x);
      const ay = toY(anc.y);
      const col = patternColor(anc.pattern_id);
      const cid = `pattern:${anc.pattern_id}`;
      const isSel = state.selectedClusterId === cid;
      const op = hasFilter && !isSel ? 0.35 : 1;
      parts.push(`<g class="scatter-anchor" data-cluster-id="${escapeHtml(cid)}" data-anchor-pid="${escapeHtml(anc.pattern_id)}" opacity="${op}">
        <polygon points="${ax},${ay - 6} ${ax + 6},${ay} ${ax},${ay + 6} ${ax - 6},${ay}" fill="${col}" stroke="#ffffff" stroke-width="1.5" />
      </g>`);
    }
  }

  // Draw sample points
  const clusterById = Object.fromEntries(clusters.map((c) => [c.cluster_id, c]));
  for (const pt of points) {
    const px = toX(pt.x);
    const py = toY(pt.y);
    const cl = clusterById[pt.cluster_id];
    const col = pt.point_type === 'unmatched_outlier' ? '#e11d48' : clusterColor(cl);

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
    const strokeW = isThisSelected ? 2.2 : 1.2;

    if (pt.point_type === 'unmatched_outlier') {
      const s = isThisSelected ? 7 : 5.5;
      parts.push(`<polygon class="scatter-point" data-sample-id="${escapeHtml(pt.sample_id)}" points="${px},${py - s} ${px + s},${py} ${px},${py + s} ${px - s},${py}" fill="${col}" stroke="${strokeCol}" stroke-width="${strokeW}" opacity="${op}" />`);
    } else {
      const r = isThisSelected ? 6.5 : (pt.point_type === 'matched_anchored' ? 4.8 : 5.2);
      parts.push(`<circle class="scatter-point" data-sample-id="${escapeHtml(pt.sample_id)}" cx="${px}" cy="${py}" r="${r}" fill="${col}" stroke="${strokeCol}" stroke-width="${strokeW}" opacity="${op}" />`);
    }
  }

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
      const left = Math.min(rect.width - 250, Math.max(8, e.clientX - rect.left + 12));
      const top = Math.min(rect.height - 95, Math.max(8, e.clientY - rect.top - 10));
      const statusStr = pt.matched_pattern
        ? `提前命中【${pt.matched_pattern_label}】`
        : pt.is_outlier
          ? `未匹配 · 高维离群 (异常分 ${(pt.anomaly_score * 100).toFixed(0)}%)`
          : `未匹配 · 通用检测 (异常分 ${((pt.anomaly_score || 0) * 100).toFixed(0)}%)`;
      tooltip.innerHTML = `
        <div><strong>${escapeHtml(pt.sample_name)}</strong></div>
        <div>${escapeHtml(statusStr)}</div>
        <div>耗时 ${fmtMs(pt.total_controlled_ms)} · 新算 ${pt.computed_ops.length} 项 / 复用 ${pt.reused_ops.length} 项</div>
        <div style="color:#94a3b8;font-size:10px;margin-top:2px">${escapeHtml(pt.positioning_note)}</div>
      `;
      tooltip.style.left = `${left}px`;
      tooltip.style.top = `${top}px`;
      tooltip.classList.remove('hidden');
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
  state.selectedClusterId = clusterId;
  state.selectedSampleId = null;
  state.brushedSampleIds = null;
  state.runReport = null;
  state.focusedSampleName = null;

  if (clusterId?.startsWith('pattern:')) {
    state.selectedNodeId = clusterId.slice('pattern:'.length);
  }
  renderTreeFocusChip();
  renderTreeSvg();
  renderInspector();
  renderPatternList();
  renderScatterplot();
  renderClusterList();
  renderClusterDetail();
}

function selectSample(sampleId) {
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
    if (run.matched_pattern) state.selectedNodeId = run.matched_pattern;
  }
  renderTreeFocusChip();
  renderTreeSvg();
  renderInspector();
  renderPatternList();
  renderScatterplot();
  renderClusterList();
  renderClusterDetail();
}

function renderClusterList() {
  const listEl = document.getElementById('cluster-list');
  const hintEl = document.getElementById('cluster-count-hint');
  const sc = state.batchData?.scatterplot;
  if (!sc || !sc.clusters?.length) {
    listEl.innerHTML = '<div class="cluster-empty">暂无批次聚类数据</div>';
    hintEl.textContent = '--';
    return;
  }

  const clusters = state.unmatchedOnly
    ? sc.clusters.filter((c) => c.kind !== 'known_pattern')
    : sc.clusters;
  hintEl.textContent = `${clusters.length} 组 · 共 ${sc.summary.total_samples} 张`;

  listEl.innerHTML = clusters.map((c) => {
    const col = clusterColor(c);
    const active = state.selectedClusterId === c.cluster_id ? 'active' : '';
    const pct = Math.round(c.batch_ratio * 1000) / 10;
    const tag = c.kind === 'known_pattern'
      ? `P${c.current_priority_rank ?? '-'}`
      : c.kind === 'unmatched_outlier'
        ? '离群'
        : c.is_suspicious ? '新可疑' : '正常簇';
    return `<div class="cluster-item ${active}" data-cluster-id="${escapeHtml(c.cluster_id)}">
      <div class="cluster-row-top">
        <div class="cluster-name-wrap">
          <span class="cluster-swatch" style="background:${col}"></span>
          <span class="cluster-name">${escapeHtml(c.label)}</span>
        </div>
        <span class="cluster-metric">${c.count}张 (${pct}%) · ${tag}</span>
      </div>
      <div class="cluster-bar-track">
        <div class="cluster-bar-fill" style="width:${Math.max(4, pct)}%;background:${col}"></div>
      </div>
    </div>`;
  }).join('');

  listEl.querySelectorAll('.cluster-item').forEach((el) => {
    el.addEventListener('click', () => selectCluster(el.getAttribute('data-cluster-id')));
  });
}

function renderClusterDetail() {
  const box = document.getElementById('cluster-detail');
  const sc = state.batchData?.scatterplot;
  if (!sc) {
    box.innerHTML = '<div class="cluster-empty">运行一批样本后，点击散点图聚类、单点或拖拽框选，可在此查看数量占比与检测树联动操作。</div>';
    return;
  }

  // Case 1: Brush selection summary
  if (state.brushedSampleIds && state.brushedSampleIds.size > 0) {
    const pts = (sc.points || []).filter((p) => state.brushedSampleIds.has(p.sample_id));
    const total = sc.summary.total_samples || 1;
    const matchedCnt = pts.filter((p) => p.matched_pattern).length;
    const unmCnt = pts.length - matchedCnt;
    const outCnt = pts.filter((p) => p.is_outlier).length;
    const byLabel = {};
    for (const p of pts) {
      const k = p.matched_pattern_label || (p.is_outlier ? '未匹配离群' : '未匹配通用');
      byLabel[k] = (byLabel[k] || 0) + 1;
    }
    const tags = Object.entries(byLabel).map(([k, v]) => `<span class="detail-tag">${escapeHtml(k)}: ${v}张</span>`).join('');
    const chips = pts.slice(0, 8).map((p) => `<button class="sample-chip" data-sid="${escapeHtml(p.sample_id)}">${escapeHtml(p.sample_name)}</button>`).join('');

    box.innerHTML = `
      <div class="detail-header">
        <span class="detail-title">框选区域统计</span>
        <span class="pill pill-info">${pts.length} 张 (${fmtPct(pts.length / total)})</span>
      </div>
      <div class="detail-kpis">
        <div class="detail-kpi"><span>占本批总样本</span><strong>${fmtPct(pts.length / total)}</strong></div>
        <div class="detail-kpi"><span>构成 (命中 / 通用 / 离群)</span><strong>${matchedCnt} / ${unmCnt} / ${outCnt}</strong></div>
      </div>
      <div class="detail-tags">${tags}</div>
      <div class="sample-chips">${chips}</div>
    `;
    box.querySelectorAll('.sample-chip').forEach((btn) => {
      btn.addEventListener('click', () => selectSample(btn.getAttribute('data-sid')));
    });
    return;
  }

  // Case 2: Single sample detail
  if (state.selectedSampleId) {
    const pt = (sc.points || []).find((p) => p.sample_id === state.selectedSampleId);
    if (pt) {
      const topFeatTags = (pt.top_deviating_features || [])
        .map((f) => `<span class="detail-tag">${escapeHtml(f.label)}: z=${f.z_score > 0 ? '+' : ''}${f.z_score}</span>`)
        .join('');
      box.innerHTML = `
        <div class="detail-header">
          <span class="detail-title">${escapeHtml(pt.sample_name)}</span>
          <span class="pill ${pt.matched_pattern ? 'pill-warn' : pt.is_outlier ? 'pill-err' : 'pill-ok'}">
            ${pt.matched_pattern ? escapeHtml(pt.matched_pattern_label) : pt.is_outlier ? '高维离群' : '通用检测'}
          </span>
        </div>
        <div class="detail-kpis">
          <div class="detail-kpi"><span>耗时</span><strong>${fmtMs(pt.total_controlled_ms)}</strong></div>
          <div class="detail-kpi"><span>计算 / 复用算子</span><strong>${pt.computed_ops.length} 新算 · ${pt.reused_ops.length} 复用</strong></div>
        </div>
        ${topFeatTags ? `<div class="detail-tags">${topFeatTags}</div>` : ''}
        <div class="detail-note">${escapeHtml(pt.positioning_note)}。上方检测树已高亮此图执行路径。</div>
      `;
      return;
    }
  }

  // Case 3: Selected cluster detail
  const cl = (sc.clusters || []).find((c) => c.cluster_id === state.selectedClusterId) || sc.clusters?.[0];
  if (!cl) {
    box.innerHTML = '<div class="cluster-empty">本批无可用聚类。</div>';
    return;
  }

  const ptsInCluster = (sc.points || []).filter((p) => p.cluster_id === cl.cluster_id);
  const sampleChips = ptsInCluster.slice(0, 6)
    .map((p) => `<button class="sample-chip" data-sid="${escapeHtml(p.sample_id)}" title="点击在检测树中高亮此图路径">${escapeHtml(p.sample_name)}</button>`)
    .join('');

  if (cl.kind === 'known_pattern') {
    const anchorNote = cl.anchor_source === 'verified_cases'
      ? '由案例库完整特征原型锚定'
      : '由规则方向引导锚定（待积累完整案例原型）';
    const ruleTags = (cl.top_features || [])
      .map((f) => `<span class="detail-tag">${escapeHtml(f.label)} ${escapeHtml(f.rule)}</span>`)
      .join('');
    box.innerHTML = `
      <div class="detail-header">
        <span class="detail-title">${escapeHtml(cl.label)}（已知模式团）</span>
        <span class="pill pill-warn">占本批 ${fmtPct(cl.batch_ratio)}</span>
      </div>
      <div class="detail-kpis">
        <div class="detail-kpi"><span>命中数量 / 占比</span><strong>${cl.count} 张 (${fmtPct(cl.batch_ratio)})</strong></div>
        <div class="detail-kpi"><span>当前树顺序 / 均耗时</span><strong>P${cl.current_priority_rank ?? '-'} · ${fmtMs(cl.mean_controlled_ms)}</strong></div>
      </div>
      <div class="detail-tags">${ruleTags}</div>
      <div class="detail-note">${anchorNote}；团内样本未补算剩余特征、未补零。</div>
      <div class="detail-actions">
        <button id="btn-promote-pattern" class="btn-chip btn-chip-accent">将此模式移至树顶 (P1)</button>
        <button id="btn-apply-freq-order" class="btn-chip">按本批频次重排检测树</button>
      </div>
      <div class="sample-chips">${sampleChips}</div>
    `;
    document.getElementById('btn-promote-pattern')?.addEventListener('click', () => {
      const idx = state.currentOrder.indexOf(cl.pattern_id);
      if (idx > 0) {
        const next = [...state.currentOrder];
        const [item] = next.splice(idx, 1);
        next.unshift(item);
        applyNewOrder(next);
      }
    });
    document.getElementById('btn-apply-freq-order')?.addEventListener('click', applyFrequencyOrder);
  } else {
    const featTags = (cl.top_features || [])
      .map((f) => `<span class="detail-tag">${escapeHtml(f.label)} (z=${f.z_score > 0 ? '+' : ''}${f.z_score})</span>`)
      .join('');
    const nearestHtml = cl.nearest_pattern
      ? `<div class="detail-note">高维最近已知模式：<strong>${escapeHtml(cl.nearest_pattern.label)}</strong>（距离 ${cl.nearest_pattern.high_d_distance}）— ${cl.nearest_pattern.high_d_distance < 1.3 ? '可能是该模式规则偏严漏检的变体' : '与已知模式距离较远，建议送干预验证并归纳新模式'}</div>`
      : '';
    box.innerHTML = `
      <div class="detail-header">
        <span class="detail-title">${escapeHtml(cl.label)}</span>
        <span class="pill ${cl.is_suspicious ? 'pill-err' : 'pill-ok'}">占本批 ${fmtPct(cl.batch_ratio)}</span>
      </div>
      <div class="detail-kpis">
        <div class="detail-kpi"><span>数量 / 占本批比重</span><strong>${cl.count} 张 (${fmtPct(cl.batch_ratio)})</strong></div>
        <div class="detail-kpi"><span>高维平均异常分</span><strong>${fmtPct(cl.mean_anomaly_score)}</strong></div>
      </div>
      ${featTags ? `<div class="detail-tags">${featTags}</div>` : ''}
      ${nearestHtml}
      <div class="sample-chips">${sampleChips}</div>
    `;
  }

  box.querySelectorAll('.sample-chip').forEach((btn) => {
    btn.addEventListener('click', () => selectSample(btn.getAttribute('data-sid')));
  });
}

// ---------------- Pattern Order Sidebar ----------------

function renderPatternList() {
  const ul = document.getElementById('pattern-list');
  ul.innerHTML = '';
  const stepMap = Object.fromEntries((state.plan?.pattern_steps || []).map((s) => [s.pattern_id, s]));
  const deltaMap = state.plan?.plan_diff?.pattern_deltas || {};
  const hitMap = getBatchHitMap();
  const batchTotal = getBatchTotalCount();

  state.currentOrder.forEach((pid, idx) => {
    const p = state.patternsById[pid];
    const step = stepMap[pid];
    const deltaInfo = deltaMap[pid];
    const matched = state.runReport?.matched_pattern === pid;
    const isClusterSel = state.selectedClusterId === `pattern:${pid}`;
    const hits = hitMap[pid] || 0;

    const li = document.createElement('li');
    li.className = `pattern-item ${matched ? 'matched' : ''} ${isClusterSel ? 'cluster-selected' : ''}`;
    li.draggable = true;
    li.dataset.pid = pid;
    li.dataset.idx = String(idx);

    const currMs = step ? (step.cumulative_cost_ms ?? step.marginal_estimated_cost_ms) : null;
    const costStr = currMs !== null ? fmtMs(currMs) : '--';
    const delta = deltaInfo ? deltaInfo.delta_ms : null;
    let deltaHtml = '';
    if (delta !== null && Math.abs(delta) >= 0.01) {
      if (delta < 0) {
        deltaHtml = `<span class="text-green">较上次 -${fmtMs(Math.abs(delta))}</span>`;
      } else {
        deltaHtml = `<span style="color:#ea580c">较上次 +${fmtMs(delta)}</span>`;
      }
    }
    const hitBadge = batchTotal > 0 && hits > 0
      ? `<span class="hit-badge">${hits}张 · ${Math.round((hits / batchTotal) * 100)}%</span>`
      : '';

    li.innerHTML = `
      <span class="rank-badge">${idx + 1}</span>
      <div class="pattern-info">
        <div class="pattern-title-row">
          <span class="pattern-title">${escapeHtml(p?.label || pid)}</span>
          ${hitBadge}
        </div>
        <div class="pattern-sub">
          <span>耗时 ${costStr}</span>
          ${deltaHtml}
        </div>
      </div>
      <div class="pattern-actions">
        <button class="mini-btn" data-act="top" title="置顶">⤒</button>
        <button class="mini-btn" data-act="up" title="上移">↑</button>
        <button class="mini-btn" data-act="down" title="下移">↓</button>
      </div>
    `;

    li.querySelector('[data-act="top"]').addEventListener('click', (e) => {
      e.stopPropagation();
      if (idx === 0) return;
      const next = [...state.currentOrder];
      const [item] = next.splice(idx, 1);
      next.unshift(item);
      applyNewOrder(next);
    });
    li.querySelector('[data-act="up"]').addEventListener('click', (e) => {
      e.stopPropagation();
      if (idx === 0) return;
      const next = [...state.currentOrder];
      [next[idx - 1], next[idx]] = [next[idx], next[idx - 1]];
      applyNewOrder(next);
    });
    li.querySelector('[data-act="down"]').addEventListener('click', (e) => {
      e.stopPropagation();
      if (idx === state.currentOrder.length - 1) return;
      const next = [...state.currentOrder];
      [next[idx + 1], next[idx]] = [next[idx], next[idx + 1]];
      applyNewOrder(next);
    });
    li.addEventListener('click', () => {
      state.selectedNodeId = pid;
      if (hits > 0) {
        selectCluster(`pattern:${pid}`);
      } else {
        renderTreeSvg();
        renderInspector();
      }
    });

    li.addEventListener('dragstart', (e) => {
      li.classList.add('dragging');
      e.dataTransfer.setData('text/plain', String(idx));
    });
    li.addEventListener('dragend', () => {
      li.classList.remove('dragging');
      ul.querySelectorAll('.drag-over').forEach((n) => n.classList.remove('drag-over'));
    });
    li.addEventListener('dragover', (e) => {
      e.preventDefault();
      li.classList.add('drag-over');
    });
    li.addEventListener('dragleave', () => li.classList.remove('drag-over'));
    li.addEventListener('drop', (e) => {
      e.preventDefault();
      li.classList.remove('drag-over');
      const fromIdx = Number(e.dataTransfer.getData('text/plain'));
      const toIdx = idx;
      if (Number.isNaN(fromIdx) || fromIdx === toIdx) return;
      const next = [...state.currentOrder];
      const [moved] = next.splice(fromIdx, 1);
      next.splice(toIdx, 0, moved);
      applyNewOrder(next);
    });

    ul.appendChild(li);
  });
}

function renderDiffBanner() {
  const banner = document.getElementById('diff-banner');
  const diff = state.plan?.plan_diff;
  if (!diff || (!diff.moved_earlier.length && !diff.moved_later.length)) {
    banner.classList.add('hidden');
    return;
  }
  const groupByTreeNode = (items) => {
    const map = new Map();
    for (const x of items) {
      const nd = opTreeNode(x.operation_id);
      const key = nd ? nd.id : x.operation_id;
      if (!map.has(key)) {
        map.set(key, {
          nodeId: nd ? nd.id : null,
          label: nd ? nd.label : opLabel(x.operation_id),
          prevSeq: x.previous_sequence,
          newSeq: x.new_sequence,
        });
      } else {
        const cur = map.get(key);
        cur.prevSeq = Math.min(cur.prevSeq, x.previous_sequence);
        cur.newSeq = Math.min(cur.newSeq, x.new_sequence);
      }
    }
    return [...map.values()];
  };

  const earlierNodes = groupByTreeNode(diff.moved_earlier);
  const laterNodes = groupByTreeNode(diff.moved_later);
  const up = earlierNodes.slice(0, 6).map((x) =>
    `<span class="diff-tag diff-up" ${x.nodeId ? `data-focus-node="${x.nodeId}" style="cursor:pointer" title="点击定位到树上该节点"` : ''}>←提前: ${escapeHtml(x.label)}</span>`
  ).join('');
  const down = laterNodes.slice(0, 6).map((x) =>
    `<span class="diff-tag diff-down" ${x.nodeId ? `data-focus-node="${x.nodeId}" style="cursor:pointer" title="点击定位到树上该节点"` : ''}>延后→: ${escapeHtml(x.label)}</span>`
  ).join('');
  banner.innerHTML = `<strong>上游节点自动重排：</strong> ${up} ${down}`;
  banner.classList.remove('hidden');

  banner.querySelectorAll('[data-focus-node]').forEach((el) => {
    el.addEventListener('click', () => {
      state.selectedNodeId = el.getAttribute('data-focus-node');
      renderTreeSvg();
      renderInspector();
    });
  });
}

function updateStats() {
  const s = state.plan?.summary;
  document.getElementById('stat-full-ms').textContent = s ? fmtMs(s.worst_case_full_cost_ms) : '--';
  document.getElementById('stat-saved-ms').textContent = s ? fmtMs(s.estimated_reuse_savings_ms) : '--';
  const runLabel = document.getElementById('stat-run-label');
  const runVal = document.getElementById('stat-run-ms');
  if (state.runReport) {
    runLabel.textContent = '当前单图耗时';
    runVal.textContent = fmtMs(state.runReport.summary.total_controlled_ms);
  } else if (state.batchData?.batch?.runs?.length) {
    const runs = state.batchData.batch.runs;
    const avgCtrl = runs.reduce((a, r) => a + (r.summary?.total_controlled_ms || 0), 0) / runs.length;
    runLabel.textContent = '本批平均耗时';
    runVal.textContent = fmtMs(avgCtrl);
  } else {
    runLabel.textContent = '本次平均耗时';
    runVal.textContent = '--';
  }
}

async function applyNewOrder(nextOrder) {
  state.previousOrder = [...state.currentOrder];
  state.previousPlan = state.plan;
  state.currentOrder = nextOrder;
  state.runReport = null;
  state.focusedSampleName = null;
  const runSummaryEl = document.getElementById('run-summary');
  if (runSummaryEl) runSummaryEl.classList.add('hidden');
  renderTreeFocusChip();
  await refreshPlan();
}

function applyFrequencyOrder() {
  const suggested = state.batchData?.scatterplot?.summary?.frequency_suggested_order;
  if (!suggested || !suggested.length) return;
  const remaining = state.currentOrder.filter((id) => !suggested.includes(id));
  applyNewOrder([...suggested, ...remaining]);
}

async function refreshPlan() {
  const res = await fetch('/api/detection/priority/plan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      pattern_order: state.currentOrder,
      previous_order: state.previousOrder,
    }),
  });
  if (!res.ok) throw new Error('生成调度计划失败');
  state.plan = await res.json();
  updateStats();
  renderPatternList();
  renderDiffBanner();
  renderTreeSvg();
  renderInspector();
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

function renderBatchHistory() {
  const box = document.getElementById('batch-history-box');
  const list = document.getElementById('batch-history-list');
  if (!box || !list) return;
  if (!state.batchHistory.length) {
    box.classList.add('hidden');
    list.innerHTML = '';
    return;
  }
  box.classList.remove('hidden');
  const items = [...state.batchHistory].reverse();
  list.innerHTML = items.map((rec, revIdx) => {
    const isLatest = revIdx === 0;
    let deltaSpan = '<span class="hint">基准批</span>';
    if (rec.deltaMean !== null && rec.deltaMean !== undefined) {
      const cls = rec.deltaMean <= 0 ? 'delta-good' : 'delta-warn';
      const sign = rec.deltaMean > 0 ? '+' : '-';
      const pct = rec.deltaPct !== null && rec.deltaPct !== undefined
        ? ` (${rec.deltaMean > 0 ? '+' : ''}${rec.deltaPct.toFixed(1)}%)`
        : '';
      deltaSpan = `<span class="${cls}">较第${rec.prevBatchIndex}批 ${sign}${fmtMs(Math.abs(rec.deltaMean))}${pct}</span>`;
    }
    const matchedStr = rec.matchedMeanMs !== null && rec.matchedMeanMs !== undefined
      ? `命中均 ${fmtMs(rec.matchedMeanMs)}`
      : '命中 0';
    return `<div class="batch-history-item ${isLatest ? 'is-latest' : ''}">
      <div class="bh-top">
        <strong>第 ${rec.batchIndex} 批 · ${rec.sampleCount}张 · 均 ${fmtMs(rec.meanMs)}</strong>
        ${deltaSpan}
      </div>
      <div class="bh-sub">
        <span>命中 ${rec.matchedCount} (${Math.round((rec.matchedRatio || 0) * 100)}%)</span>
        <span>${matchedStr}</span>
        <span>总 ${fmtMs(rec.totalMs)}</span>
        <span>P1: ${escapeHtml(rec.topPatternLabel)}</span>
        <button class="bh-restore-btn" data-batch-idx="${rec.batchIndex}">恢复此顺序</button>
      </div>
    </div>`;
  }).join('');

  list.querySelectorAll('.bh-restore-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const idx = Number(btn.getAttribute('data-batch-idx'));
      const rec = state.batchHistory.find((r) => r.batchIndex === idx);
      if (rec?.patternOrder?.length) {
        const validOrder = rec.patternOrder.filter((id) => Boolean(state.patternsById[id]));
        const missing = state.defaultOrder.filter((id) => !validOrder.includes(id));
        applyNewOrder([...validOrder, ...missing]);
      }
    });
  });
}

// ---------------- Batch & Single Execution ----------------

async function runBatchAndScatter(useNextOffset = false) {
  const btn = document.getElementById('btn-batch-run');
  const nextBtn = document.getElementById('btn-batch-next');
  const summaryBox = document.getElementById('batch-summary');
  const batchSize = Number(document.getElementById('batch-size-select').value || 100);
  const dsSelect = document.getElementById('dataset-select');
  const selectedId = dsSelect ? dsSelect.value : '';

  if (!selectedId || selectedId === '__add_folder__') {
    alert('请先选择一个样本集，或点击「+ 选择文件夹」添加本地图片文件夹');
    return;
  }

  const form = new FormData();
  form.append('pattern_order', JSON.stringify(state.currentOrder));
  form.append('pixel_only', 'false');
  form.append('batch_size', String(batchSize));

  let customHasMore = null;
  let customNextOffset = 0;
  if (selectedId.startsWith('custom:')) {
    const folder = (state.customFolders || {})[selectedId];
    if (!folder || !folder.files.length) {
      alert('所选自定义文件夹中没有可用图片');
      return;
    }
    if (!useNextOffset) state.batchOffset = 0;
    const start = state.batchOffset;
    const slice = folder.files.slice(start, start + batchSize);
    if (!slice.length) {
      alert('该文件夹的图片已全部处理完毕，可点「运行本批检测」从头开始');
      return;
    }
    for (const f of slice) {
      form.append('files', f);
    }
    customNextOffset = start + slice.length;
    customHasMore = customNextOffset < folder.files.length;
  } else {
    if (!useNextOffset) state.batchOffset = 0;
    form.append('dataset_ids', JSON.stringify([selectedId]));
    form.append('offset', String(state.batchOffset));
  }

  btn.disabled = true;
  nextBtn.disabled = true;
  btn.textContent = '正在按检测树执行本批...';
  summaryBox.className = 'run-summary';
  summaryBox.innerHTML = '<div><strong>检测进行中：</strong>正在准备样本并启动检测树...</div>';

  const progressTimer = setInterval(async () => {
    try {
      const pRes = await fetch('/api/detection/priority/batch-progress');
      if (!pRes.ok) return;
      const p = await pRes.json();
      if (p.running && p.total > 0) {
        const pct = Math.round((p.done / p.total) * 100);
        btn.textContent = `检测中 ${p.done}/${p.total} (${pct}%)`;
        summaryBox.innerHTML = `
          <div><strong>正在检测第 ${Math.min(p.done + 1, p.total)} / ${p.total} 张（${pct}%）</strong> · 已用时 ${p.elapsed_s}s · 已命中 ${p.matched_count} 张</div>
          <div style="color:#64748b;font-size:10.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">当前图片：${escapeHtml(p.current_sample || '-')}</div>
        `;
      }
    } catch {
      // ignore transient polling errors
    }
  }, 1000);

  try {
    const res = await fetch('/api/detection/priority/batch-scatter', { method: 'POST', body: form });
    const data = await res.json();
    if (!res.ok) throw new Error(data?.error?.message || '分批运行失败');

    state.batchData = data;
    state.runReport = null;
    state.focusedSampleName = null;
    state.selectedSampleId = null;
    state.brushedSampleIds = null;
    state.selectedClusterId = data.scatterplot?.clusters?.[0]?.cluster_id || null;
    if (customHasMore !== null) {
      state.batchOffset = customNextOffset;
    } else {
      state.batchOffset = (data.batch_meta.offset || 0) + (data.batch_meta.batch_size || 0);
    }

    const scSum = data.scatterplot.summary;
    const badge = document.getElementById('batch-badge');
    badge.className = 'pill pill-ok';
    badge.textContent = `当前批次: ${scSum.total_samples} 张 · 命中 ${scSum.matched_count} (${Math.round(scSum.matched_ratio * 100)}%) · 通用 ${scSum.unmatched_full_count} (${Math.round(scSum.unmatched_ratio * 100)}%)`;

    document.getElementById('btn-preset-freq').disabled = false;
    const hasMore = customHasMore !== null ? customHasMore : Boolean(data.batch_meta.has_more);
    nextBtn.classList.toggle('hidden', !hasMore);

    const agg = data.batch.aggregate;
    const prevRec = state.batchHistory.length ? state.batchHistory[state.batchHistory.length - 1] : null;
    const meanMs = agg.mean_time_ms ?? agg.mean_elapsed_ms ?? 0;
    const totalMs = agg.total_time_ms ?? agg.total_elapsed_ms ?? 0;
    const matchedMeanMs = agg.matched_mean_time_ms ?? null;
    const deltaMean = prevRec ? (meanMs - prevRec.meanMs) : null;
    const deltaPct = (prevRec && prevRec.meanMs > 0) ? ((deltaMean / prevRec.meanMs) * 100) : null;
    const deltaMatched = (prevRec && matchedMeanMs !== null && prevRec.matchedMeanMs !== null)
      ? (matchedMeanMs - prevRec.matchedMeanMs)
      : null;

    const batchRec = {
      batchIndex: state.batchHistory.length + 1,
      timestamp: new Date().toLocaleTimeString('zh-CN', { hour12: false }),
      sampleCount: scSum.total_samples,
      offsetStart: (data.batch_meta?.offset ?? 0) + 1,
      offsetEnd: (data.batch_meta?.offset ?? 0) + scSum.total_samples,
      matchedCount: scSum.matched_count,
      matchedRatio: scSum.matched_ratio,
      meanMs,
      totalMs,
      matchedMeanMs,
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
    state.batchHistory.push(batchRec);
    saveBatchHistory();

    let compareHtml = '';
    if (prevRec && deltaMean !== null) {
      const cls = deltaMean <= 0 ? 'delta-good' : 'delta-warn';
      const sign = deltaMean > 0 ? '+' : '-';
      const pctStr = deltaPct !== null ? ` (${deltaMean > 0 ? '+' : ''}${deltaPct.toFixed(1)}%)` : '';
      const matchedCmp = deltaMatched !== null
        ? ` · 命中均耗时 <span class="${deltaMatched <= 0 ? 'delta-good' : 'delta-warn'}">${deltaMatched > 0 ? '+' : '-'}${fmtMs(Math.abs(deltaMatched))}</span>`
        : '';
      compareHtml = `<div class="batch-compare-line">较第 ${prevRec.batchIndex} 批：单图均耗时 <span class="${cls}">${sign}${fmtMs(Math.abs(deltaMean))}${pctStr}</span>${matchedCmp}</div>`;
    }

    summaryBox.className = 'run-summary is-unmatched';
    summaryBox.innerHTML = `
      <div><strong>第 ${batchRec.batchIndex} 批完成（${scSum.total_samples} 张）：</strong>提前命中 ${scSum.matched_count} 张 (${Math.round(scSum.matched_ratio * 100)}%) · 通用 ${scSum.unmatched_full_count} 张 · 离群 ${scSum.outlier_count} 张</div>
      <div><strong>耗时指标：</strong>单图均耗时 <strong>${fmtMs(meanMs)}</strong> · 总耗时 ${fmtMs(totalMs)}${matchedMeanMs !== null ? ` · 命中均耗时 ${fmtMs(matchedMeanMs)}` : ''}</div>
      <div><strong>复用与跳过：</strong>均新算 ${agg.mean_operations_computed ?? '-'} 项 · 均复用 ${agg.mean_operations_reused ?? '-'} 项 · 均跳过 ${agg.mean_patterns_skipped ?? '-'} 模式</div>
      ${compareHtml}
    `;

    renderBatchHistory();
    updateStats();
    renderTreeFocusChip();
    renderPatternList();
    renderTreeSvg();
    renderInspector();
    renderScatterplot();
    renderClusterList();
    renderClusterDetail();
  } catch (err) {
    summaryBox.className = 'run-summary';
    summaryBox.innerHTML = `<span style="color:#e11d48">运行失败：${escapeHtml(err.message)}</span>`;
  } finally {
    clearInterval(progressTimer);
    btn.disabled = false;
    nextBtn.disabled = false;
    btn.textContent = '按当前树运行本批检测';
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
    renderPatternList();
    renderTreeSvg();
    renderInspector();

    const s = data.summary;
    const isMatched = Boolean(data.matched_pattern);
    summaryBox.className = `run-summary ${isMatched ? 'is-matched' : 'is-unmatched'}`;
    summaryBox.innerHTML = `
      <div><strong>结果：</strong>${isMatched ? `疑似命中【${escapeHtml(data.matched_pattern_label)}】→ 转入隐藏状态筛选` : '所有模式未命中 → 已补齐通用特征，转入通用候选筛选'}</div>
      <div><strong>总耗时：</strong>${fmtMs(s.total_controlled_ms)}</div>
      <div><strong>计算统计：</strong>新算 ${s.operations_computed} 项 · 复用 ${s.operations_reused} 项 · 逻辑短路 ${s.operations_short_circuited} 项 · 跳过 ${s.patterns_skipped} 个模式</div>
      <button id="btn-jump-step3" class="jump-step3-btn">带入当前图片与可疑区域 → 进入 Step 3 干预验证</button>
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

function renderDatasetChecklist(selectValue = null) {
  const sel = document.getElementById('dataset-select');
  if (!sel) return;
  if (!state.customFolders) state.customFolders = {};

  const sorted = [...state.datasets].sort((a, b) => {
    if (a.id === 'dataset:mixed_test_batch') return -1;
    if (b.id === 'dataset:mixed_test_batch') return 1;
    return 0;
  });

  const options = [];
  for (const ds of sorted) {
    const labelText = ds.id === 'dataset:mixed_test_batch'
      ? `★ 精选混合测试集 (${ds.count} 张)`
      : `${ds.label} (${ds.count} 张)`;
    options.push(`<option value="${escapeHtml(ds.id)}">${escapeHtml(labelText)}</option>`);
  }
  for (const folder of Object.values(state.customFolders)) {
    options.push(`<option value="${escapeHtml(folder.id)}">📁 ${escapeHtml(folder.label)} (${folder.files.length} 张)</option>`);
  }
  options.push('<option value="__add_folder__">+ 添加自定义样本文件夹...</option>');
  sel.innerHTML = options.join('');

  if (selectValue) {
    sel.value = selectValue;
    state.lastDatasetValue = selectValue;
  } else if (state.lastDatasetValue && [...sel.options].some((o) => o.value === state.lastDatasetValue)) {
    sel.value = state.lastDatasetValue;
  } else if (sorted.length) {
    sel.value = sorted[0].id;
    state.lastDatasetValue = sorted[0].id;
  }
}

function setupFolderPicker() {
  const picker = document.getElementById('folder-picker');
  const btnPick = document.getElementById('btn-pick-folder');
  const sel = document.getElementById('dataset-select');
  if (!picker || !btnPick || !sel) return;

  btnPick.addEventListener('click', () => {
    picker.value = '';
    picker.click();
  });

  sel.addEventListener('change', () => {
    if (sel.value === '__add_folder__') {
      sel.value = state.lastDatasetValue || (state.datasets[0]?.id ?? '');
      picker.value = '';
      picker.click();
    } else {
      state.lastDatasetValue = sel.value;
      state.batchOffset = 0;
    }
  });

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
    if (!state.customFolders) state.customFolders = {};
    state.customFolders[folderId] = { id: folderId, label: folderName, files: imageFiles };
    state.batchOffset = 0;
    renderDatasetChecklist(folderId);
  });
}

function switchTab(tabName) {
  document.querySelectorAll('.nav-tab').forEach((b) => {
    b.classList.toggle('active', b.getAttribute('data-tab') === tabName);
  });
  document.getElementById('view-tree').classList.toggle('hidden', tabName !== 'tree');
  document.getElementById('view-step3').classList.toggle('hidden', tabName !== 'step3');
  if (tabName === 'tree') {
    fitCanvas();
  }
}

function fitCanvas() {
  const vp = document.getElementById('tree-viewport');
  const scaleX = (vp.clientWidth - 20) / CANVAS_W;
  const scaleY = (vp.clientHeight - 20) / CANVAS_H;
  state.zoom = Math.max(0.38, Math.min(1.05, Math.min(scaleX, scaleY)));
  renderTreeSvg();
}

async function init() {
  const backendBadge = document.getElementById('backend-badge');
  const timingBadge = document.getElementById('timing-badge');
  try {
    const [patRes, sampRes, dsRes] = await Promise.all([
      fetch('/api/detection/priority/patterns'),
      fetch('/api/detection/priority/samples'),
      fetch('/api/detection/priority/datasets'),
    ]);
    if (!patRes.ok) throw new Error('后端接口不可用');
    const patData = await patRes.json();
    const sampData = sampRes.ok ? await sampRes.json() : { samples: [] };
    const dsData = dsRes.ok ? await dsRes.json() : { datasets: [] };

    state.patternsById = Object.fromEntries(patData.patterns.map((p) => [p.id, p]));
    state.defaultOrder = [...patData.default_order];
    state.currentOrder = [...patData.default_order];
    state.controlledCosts = patData.controlled_costs_ms || {};
    state.patternEvalMs = patData.pattern_eval_ms ?? 0.05;
    state.timingMeta = patData.timing_meta;
    state.datasets = dsData.datasets || [];

    backendBadge.className = 'pill pill-ok';
    backendBadge.textContent = '后端已连接 (5000)';
    if (timingBadge) timingBadge.classList.add('hidden');

    const sel = document.getElementById('sample-select');
    if (sel) {
      sel.innerHTML = sampData.samples.length
        ? sampData.samples.map((s) => `<option value="${escapeHtml(s.name)}">${escapeHtml(s.name)}</option>`).join('')
        : '<option value="">无样本</option>';
    }

    renderDatasetChecklist();
    setupFolderPicker();
    initStep3(sampData.samples);
    await refreshPlan();
    fitCanvas();
  } catch (err) {
    backendBadge.className = 'pill pill-err';
    backendBadge.textContent = '后端未启动';
    timingBadge.textContent = err.message;
  }

  // Top-level workspace tab switching (Step 1 Tree+Scatterplot <-> Step 3 Intervention)
  document.querySelectorAll('.nav-tab').forEach((btn) => {
    btn.addEventListener('click', () => switchTab(btn.getAttribute('data-tab')));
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
  document.getElementById('btn-zoom-fit').addEventListener('click', fitCanvas);

  // Scatter controls
  document.getElementById('btn-scatter-select').addEventListener('click', () => {
    state.scatterMode = 'select';
    document.getElementById('btn-scatter-select').classList.add('active');
    document.getElementById('btn-scatter-brush').classList.remove('active');
    renderScatterplot();
  });
  document.getElementById('btn-scatter-brush').addEventListener('click', () => {
    state.scatterMode = 'brush';
    document.getElementById('btn-scatter-brush').classList.add('active');
    document.getElementById('btn-scatter-select').classList.remove('active');
    renderScatterplot();
  });
  document.getElementById('chk-unmatched-only').addEventListener('change', (e) => {
    state.unmatchedOnly = e.target.checked;
    renderScatterplot();
    renderClusterList();
  });
  document.getElementById('btn-scatter-clear').addEventListener('click', () => {
    state.selectedClusterId = null;
    state.selectedSampleId = null;
    state.brushedSampleIds = null;
    state.runReport = null;
    state.focusedSampleName = null;
    renderTreeFocusChip();
    renderTreeSvg();
    renderPatternList();
    renderScatterplot();
    renderClusterList();
    renderClusterDetail();
  });

  document.getElementById('btn-batch-run').addEventListener('click', () => runBatchAndScatter(false));
  document.getElementById('btn-batch-next').addEventListener('click', () => runBatchAndScatter(true));
  document.getElementById('btn-clear-history')?.addEventListener('click', () => {
    state.batchHistory = [];
    saveBatchHistory();
    renderBatchHistory();
  });

  loadBatchHistory();
  renderBatchHistory();

  document.querySelectorAll('[data-preset]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const preset = btn.getAttribute('data-preset');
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
  });

  window.addEventListener('resize', () => {
    if (state.batchData) renderScatterplot();
  });
}

init();

// Step 3: Automatic Image Intervention Verification (Output-Only View)
// Receives ONLY suspected-attack candidates retained by Step 2 screening,
// runs POST /api/interventions/auto-verify automatically, and displays
// original vs. post-intervention model outputs for quick human confirmation.
import { submitStep3VerdictFeedback } from './feedback.js';
import { localizedSampleCode, t } from './i18n.js';

const OTHER_ATTACK_ID = 'other_attack';
const OTHER_ATTACK_LABEL = '其他 / 未知新型攻击';

const s3 = {
  reviewQueue: [],          // suspected items handed over from Step 2
  activeQueueIndex: -1,
  reports: new Map(),       // sample_id -> auto_verify report
  imageUrls: new Map(),     // sample_id -> objectURL for original image preview
  runningSampleId: null,
  verifyProgress: null,     // { done, total, startedAt }
  verifyTimerId: null,
  batchRunToken: 0,
  batchTotal: 0,
  step1SuspectedCount: 0,
  batchLabel: '',
  patternOptions: [],       // [{ id, label, family, color }]
  patternById: {},
  reviewedOpen: false,
  reviewedFilter: 'all',    // 'all' | 'confirmed_attack' | 'false_positive' | 'uncertain'
  pickerOpen: false,        // inline dropdown inside original image card to pick any sample in current queue
  cumulativeReviewed: new Map(), // sample_id -> { sample_id, display_code, overview_index, verdict, attackType, attackTypeLabel, changedCount, totalInterventions }
  cumulativeBatchTotal: 0,  // cumulative inspected images across batches in current dataset
  onVerdictChange: null,
  onActiveItemChange: null,
};

function getItemImageUrl(item) {
  if (!item?.sample_id || !item.file) return null;
  let url = s3.imageUrls.get(item.sample_id);
  if (!url) {
    url = URL.createObjectURL(item.file);
    s3.imageUrls.set(item.sample_id, url);
  }
  return url;
}

function clearItemImageUrls() {
  for (const url of s3.imageUrls.values()) {
    URL.revokeObjectURL(url);
  }
  s3.imageUrls.clear();
}

function openImageLightbox(url, caption) {
  const lb = document.getElementById('s3-img-lightbox');
  const img = document.getElementById('s3-lightbox-img');
  const cap = document.getElementById('s3-lightbox-caption');
  if (!lb || !img || !url) return;
  img.src = url;
  if (cap) cap.textContent = caption || t("原图预览");
  lb.hidden = false;
}

function closeImageLightbox() {
  const lb = document.getElementById('s3-img-lightbox');
  if (lb) lb.hidden = true;
}

function sampleDisplayCode(item, fallbackIdx = null) {
  if (item?.display_code) return localizedSampleCode(item.display_code);
  if (Number.isInteger(item?.overview_index) && item.overview_index >= 0) {
    return t("样本 #{0}", String(item.overview_index + 1).padStart(3, '0'));
  }
  if (Number.isInteger(fallbackIdx) && fallbackIdx >= 0) {
    return t("样本 #{0}", String(fallbackIdx + 1).padStart(2, '0'));
  }
  return item?.sample_id || t("样本");
}

function buildOriginalImageCard(active) {
  const url = getItemImageUrl(active);
  const total = s3.reviewQueue.length;
  const hasPrev = s3.activeQueueIndex > 0;
  const hasNext = s3.activeQueueIndex >= 0 && s3.activeQueueIndex < total - 1;
  const navPrev = `<button type="button" class="s3-img-nav-btn is-prev" data-s3-nav="prev" title="${t("上一张")}" aria-label="${t("上一张")}" ${hasPrev ? '' : 'disabled'}>‹</button>`;
  const navNext = `<button type="button" class="s3-img-nav-btn is-next" data-s3-nav="next" title="${t("下一张")}" aria-label="${t("下一张")}" ${hasNext ? '' : 'disabled'}>›</button>`;
  const code = sampleDisplayCode(active, s3.activeQueueIndex);
  const idxTag = total > 0 && s3.activeQueueIndex >= 0 ? `${s3.activeQueueIndex + 1}/${total}` : '';

  const pickerMenu = s3.pickerOpen && total > 0
    ? `<div class="s3-sample-picker-menu" role="listbox" aria-label="${t("选择待复核样本")}">
        ${s3.reviewQueue.map((item, idx) => {
          const isCur = idx === s3.activeQueueIndex ? 'is-active' : '';
          const v = verdictDisplay(item.verdict, item.attackTypeLabel, item.attackType);
          return `<button type="button" class="s3-picker-item ${isCur}" data-pick-qidx="${idx}">
            <span class="s3-picker-code">${escapeHtml(sampleDisplayCode(item, idx))}</span>
            <span class="verdict-pill ${v.cls}">${escapeHtml(v.text)}</span>
          </button>`;
        }).join('')}
      </div>`
    : '';

  const pickerBar = `<div class="s3-img-picker-overlay">
    <button type="button" class="s3-sample-picker-btn" data-toggle-picker="1" aria-expanded="${s3.pickerOpen}" title="${t("点击下拉切换队列中的任意样本")}">
      <span class="s3-picker-label">${escapeHtml(code)}</span>
      ${idxTag ? `<span class="s3-picker-idx">${idxTag}</span>` : ''}
      <span class="s3-picker-caret">${s3.pickerOpen ? '▴' : '▾'}</span>
    </button>
    ${pickerMenu}
  </div>`;

  const isRerunning = Boolean(active?.sample_id && s3.runningSampleId === active.sample_id);
  const rerunOverlayBtn = active
    ? `<button type="button" class="s3-img-rerun-btn" data-s3-rerun="1" title="${t("重新验证当前图片")}" ${isRerunning ? 'disabled' : ''}>${isRerunning ? t("验证中…") : t("重新验证")}</button>`
    : '';

  if (!url) {
    return `<div class="s3-image-card is-empty">
      <div class="s3-image-stage">
        ${pickerBar}
        ${rerunOverlayBtn}
        ${total > 1 ? navPrev : ''}
        <div class="s3-image-placeholder side-meta">${t("当前样本未附带本地原图文件")}</div>
        ${total > 1 ? navNext : ''}
      </div>
    </div>`;
  }
  return `<div class="s3-image-card">
    <div class="s3-image-stage">
      ${pickerBar}
      ${rerunOverlayBtn}
      ${navPrev}
      <button type="button" class="s3-image-preview-btn" data-zoom-url="${escapeHtml(url)}" data-zoom-title="${escapeHtml(code)}" title="${t("点击放大查看原图")}">
        <img class="s3-orig-thumb" src="${escapeHtml(url)}" alt="${escapeHtml(code)}" />
        <span class="s3-zoom-hint">${t("放大")}</span>
      </button>
      ${navNext}
    </div>
  </div>`;
}

function escapeHtml(str) {
  return String(str ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function fmtPct(ratio) {
  if (!Number.isFinite(ratio)) return '—';
  return `${(ratio * 100).toFixed(1)}%`;
}

function resolveAttackTypeLabel(typeId) {
  if (!typeId || typeId === OTHER_ATTACK_ID) return OTHER_ATTACK_LABEL;
  return s3.patternById[typeId]?.label || typeId;
}

function attackTypeCaption(typeId, label = resolveAttackTypeLabel(typeId)) {
  return s3.patternById[typeId]?.isCustom ? label : t(label);
}

function resolveAttackTypeColor(typeId) {
  if (!typeId || typeId === OTHER_ATTACK_ID) return '#7c3aed';
  return s3.patternById[typeId]?.color || '#ea580c';
}

function defaultAttackTypeForItem(item) {
  if (item?.attackType) return item.attackType;
  if (item?.matched_pattern && s3.patternById[item.matched_pattern]) {
    return item.matched_pattern;
  }
  return OTHER_ATTACK_ID;
}

function populateAttackTypeSelect() {
  const select = document.getElementById('s3-attack-type-select');
  if (!select) return;
  const textOps = s3.patternOptions.filter((p) => p.family === 'text');
  const pixelOps = s3.patternOptions.filter((p) => p.family === 'pixel');
  const otherOps = s3.patternOptions.filter((p) => p.family !== 'text' && p.family !== 'pixel');

  const optHtml = (p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(attackTypeCaption(p.id))}</option>`;
  const parts = [];
  if (textOps.length) parts.push(`<optgroup label="${t("文字注入类")}">${textOps.map(optHtml).join('')}</optgroup>`);
  if (pixelOps.length) parts.push(`<optgroup label="${t("像素扰动类")}">${pixelOps.map(optHtml).join('')}</optgroup>`);
  if (otherOps.length) parts.push(`<optgroup label="${t("其他规则类")}">${otherOps.map(optHtml).join('')}</optgroup>`);
  parts.push(`<option value="${OTHER_ATTACK_ID}">${attackTypeCaption(OTHER_ATTACK_ID)}</option>`);
  select.innerHTML = parts.join('');
}

function verdictDisplay(verdict, attackTypeLabel = null, typeId) {
  if (verdict === 'confirmed_attack') {
    return {
      text: attackTypeLabel ? t("确认攻击 · {0}", attackTypeCaption(typeId, attackTypeLabel)) : t("确认攻击"),
      cls: 'verdict-attack',
    };
  }
  if (verdict === 'false_positive') return { text: t("误报放行"), cls: 'verdict-fp' };
  if (verdict === 'uncertain') return { text: t("不确定"), cls: 'verdict-uncertain' };
  return { text: t("未复核"), cls: '' };
}

function findNextUnreviewedIndex(afterIndex) {
  const total = s3.reviewQueue.length;
  if (!total) return -1;
  for (let offset = 1; offset <= total; offset += 1) {
    const idx = (afterIndex + offset) % total;
    if (!s3.reviewQueue[idx].verdict) return idx;
  }
  return -1;
}

function renderQueueHeader() {
  const total = s3.reviewQueue.length;
  const doneEl = document.getElementById('s3-queue-done');
  const navEl = document.getElementById('s3-queue-nav');
  const verdictBar = document.getElementById('s3-verdict-bar');
  const rerunBtn = document.getElementById('s3-btn-rerun');
  const startBtn = document.getElementById('s3-btn-start-verify');
  const typeSelect = document.getElementById('s3-attack-type-select');
  const verdictEl = document.getElementById('s3-queue-verdict');

  if (navEl) navEl.hidden = false;
  if (verdictBar) verdictBar.hidden = false;

  if (!total) {
    if (doneEl) doneEl.textContent = t("暂无疑似样本");
    if (rerunBtn) {
      rerunBtn.hidden = true;
      rerunBtn.disabled = true;
    }
    if (startBtn) {
      startBtn.disabled = true;
      startBtn.textContent = t("等待过滤保留");
      startBtn.title = t("需先经疑似样本过滤保留样本后进入复核");
      startBtn.classList.remove('is-handoff-ready');
    }
    if (verdictEl) {
      verdictEl.textContent = t("未复核");
      verdictEl.className = 'verdict-pill';
    }
    if (typeSelect) typeSelect.disabled = true;
    verdictBar?.querySelectorAll('.s3-btn-verdict').forEach((btn) => {
      btn.disabled = true;
      btn.classList.remove('active');
    });
    renderConfirmedStats();
    return;
  }

  const doneCount = s3.reviewQueue.filter((item) => Boolean(item.verdict)).length;
  const unverifiedCount = s3.reviewQueue.filter((item) => {
    const rep = s3.reports.get(item.sample_id);
    return !rep || Boolean(rep._error);
  }).length;
  const active = s3.activeQueueIndex >= 0 ? s3.reviewQueue[s3.activeQueueIndex] : null;
  if (doneEl) doneEl.textContent = t("已复核 {0}/{1}", doneCount, total);
  if (startBtn) {
    const running = Boolean(s3.runningSampleId);
    const hasPending = unverifiedCount > 0;
    startBtn.disabled = running || !hasPending;
    startBtn.textContent = running ? t("复核中…") : (hasPending ? t("确认复核") : t("等待过滤保留"));
    startBtn.title = hasPending
      ? t("确认对过滤保留的疑似样本运行自动干预对比")
      : t("需先经疑似样本过滤保留样本后进入复核");
    startBtn.classList.toggle('is-handoff-ready', !running && hasPending);
  }

  if (active) {
    const v = verdictDisplay(active.verdict, active.attackTypeLabel, active.attackType);
    if (verdictEl) {
      verdictEl.textContent = v.text;
      verdictEl.className = `verdict-pill ${v.cls}`;
    }

    const report = s3.reports.get(active.sample_id);
    const canJudge = Boolean(report && !report._error);
    if (rerunBtn) {
      rerunBtn.hidden = false;
      rerunBtn.disabled = s3.runningSampleId === active.sample_id;
    }
    if (typeSelect) {
      typeSelect.disabled = !canJudge;
      typeSelect.value = defaultAttackTypeForItem(active);
    }
    verdictBar?.querySelectorAll('.s3-btn-verdict').forEach((btn) => {
      btn.disabled = !canJudge;
      btn.classList.toggle('active', btn.dataset.verdict === active.verdict);
    });
  } else {
    if (rerunBtn) {
      rerunBtn.hidden = true;
      rerunBtn.disabled = true;
    }
    if (typeSelect) typeSelect.disabled = true;
    verdictBar?.querySelectorAll('.s3-btn-verdict').forEach((btn) => {
      btn.disabled = true;
      btn.classList.remove('active');
    });
  }

  renderConfirmedStats();
}

function renderConfirmedStats() {
  const box = document.getElementById('s3-confirmed-stats');
  if (!box) return;
  box.hidden = false;
  const confirmedEl = document.getElementById('s3-confirmed-count');
  const fpEl = document.getElementById('s3-fp-count');
  const uncertainEl = document.getElementById('s3-uncertain-count');
  const trueRateEl = document.getElementById('s3-true-hit-rate');
  const toggleBtn = document.getElementById('s3-btn-toggle-reviewed');
  const drawerEl = document.getElementById('s3-reviewed-drawer');

  const allReviewed = [...s3.cumulativeReviewed.values()];
  const totalReviewed = allReviewed.length;
  const confirmed = allReviewed.filter((x) => x.verdict === 'confirmed_attack');
  const fpCount = allReviewed.filter((x) => x.verdict === 'false_positive').length;
  const uncertainCount = allReviewed.filter((x) => x.verdict === 'uncertain').length;

  if (!totalReviewed && !s3.reviewQueue.length) {
    if (confirmedEl) confirmedEl.textContent = '0';
    if (fpEl) fpEl.textContent = '0';
    if (uncertainEl) uncertainEl.textContent = '0';
    if (trueRateEl) trueRateEl.textContent = '—';
    if (toggleBtn) {
      toggleBtn.disabled = true;
      toggleBtn.textContent = t("明细(0) ▾");
      toggleBtn.setAttribute('aria-expanded', 'false');
    }
    if (drawerEl) {
      drawerEl.hidden = true;
      drawerEl.innerHTML = '';
    }
    return;
  }

  if (confirmedEl) confirmedEl.textContent = t("{0} 张", confirmed.length);
  if (fpEl) fpEl.textContent = t("{0} 张", fpCount);
  if (uncertainEl) uncertainEl.textContent = t("{0} 张", uncertainCount);
  if (trueRateEl) trueRateEl.textContent = totalReviewed > 0 ? fmtPct(confirmed.length / totalReviewed) : '—';

  if (toggleBtn) {
    toggleBtn.disabled = totalReviewed === 0;
    if (totalReviewed === 0) s3.reviewedOpen = false;
    toggleBtn.textContent = t("明细({0}) {1}", totalReviewed, s3.reviewedOpen ? '▴' : '▾');
    toggleBtn.setAttribute('aria-expanded', String(s3.reviewedOpen));
  }

  if (!drawerEl) return;
  if (!totalReviewed || !s3.reviewedOpen) {
    drawerEl.hidden = true;
    drawerEl.innerHTML = '';
    return;
  }

  const f = s3.reviewedFilter || 'all';
  const filtered = allReviewed.filter((x) => f === 'all' || x.verdict === f);
  const rowsHtml = filtered.length
    ? filtered.map((rec) => {
      const qIdx = s3.reviewQueue.findIndex((it) => it.sample_id === rec.sample_id);
      const isAtk = rec.verdict === 'confirmed_attack';
      const isFp = rec.verdict === 'false_positive';
      const typeId = rec.attackType || OTHER_ATTACK_ID;
      const pillColor = isAtk
        ? resolveAttackTypeColor(typeId)
        : (isFp ? '#10b981' : '#ca8a04');
      const pillText = isAtk
        ? attackTypeCaption(typeId, rec.attackTypeLabel || undefined)
        : (isFp ? t("误报放行") : t("不确定"));
      const chg = Number.isFinite(rec.totalInterventions) && rec.totalInterventions > 0
        ? ((rec.changedCount ?? 0) > 0 ? t("变化 {0}/{1}", rec.changedCount, rec.totalInterventions) : t("无变化"))
        : '—';
      const isAct = qIdx >= 0 && qIdx === s3.activeQueueIndex ? 'active' : '';
      const tag = qIdx >= 0 ? 'button' : 'div';
      const code = escapeHtml(localizedSampleCode(rec.display_code));
      const attrs = qIdx >= 0
        ? `type="button" data-reviewed-qidx="${qIdx}" title="${t("{0} · 点击切回查看", code)}"`
        : `title="${t("{0}（历史批次已复核）", code)}"`;
      return `<${tag} class="step1-sample-row ${isAct}" ${attrs}>
        <span class="step1-sample-name">${code}</span>
        <span class="step1-sample-right">
          <span class="step1-sample-pill" style="--pill-c:${pillColor}">${escapeHtml(pillText)}</span>
          <span class="step1-sample-ms">${escapeHtml(chg)}</span>
        </span>
      </${tag}>`;
    }).join('')
    : `<div class="step1-sample-empty">${t("该筛选下暂无已复核样本")}</div>`;

  drawerEl.hidden = false;
  drawerEl.innerHTML = `
    <div class="step1-region-samples-bar">
      <div class="step1-filter-bar" role="group" aria-label="${t("已复核筛选")}">
        <button type="button" class="step1-filter-btn ${f === 'all' ? 'active' : ''}" data-s3-rfilter="all">${t("全部")}</button>
        <button type="button" class="step1-filter-btn ${f === 'confirmed_attack' ? 'active' : ''}" data-s3-rfilter="confirmed_attack">${t("确认攻击")}</button>
        <button type="button" class="step1-filter-btn ${f === 'false_positive' ? 'active' : ''}" data-s3-rfilter="false_positive">${t("误报")}</button>
        <button type="button" class="step1-filter-btn ${f === 'uncertain' ? 'active' : ''}" data-s3-rfilter="uncertain">${t("不确定")}</button>
      </div>
      <span class="side-meta">${t("{0} 张", filtered.length)}</span>
    </div>
    <div class="step1-region-samples-scroll s3-reviewed-scroll">${rowsHtml}</div>
  `;
}

function exportConfirmedStats() {
  const totalInBatch = s3.batchTotal || s3.reviewQueue.length;
  const confirmed = s3.reviewQueue.filter((item) => item.verdict === 'confirmed_attack');
  const fpCount = s3.reviewQueue.filter((item) => item.verdict === 'false_positive').length;
  const uncertainCount = s3.reviewQueue.filter((item) => item.verdict === 'uncertain').length;
  const byType = {};
  for (const item of confirmed) {
    const typeId = item.attackType || OTHER_ATTACK_ID;
    if (!byType[typeId]) {
      byType[typeId] = {
        type_id: typeId,
        label: item.attackTypeLabel || resolveAttackTypeLabel(typeId),
        count: 0,
        batch_ratio: 0,
        confirmed_ratio: 0,
      };
    }
    byType[typeId].count += 1;
  }
  for (const entry of Object.values(byType)) {
    entry.batch_ratio = totalInBatch ? Number((entry.count / totalInBatch).toFixed(4)) : 0;
    entry.confirmed_ratio = confirmed.length ? Number((entry.count / confirmed.length).toFixed(4)) : 0;
  }
  const payload = {
    exported_at: new Date().toISOString(),
    batch_label: s3.batchLabel,
    batch_total: totalInBatch,
    step1_suspected_count: s3.step1SuspectedCount,
    step1_suspected_ratio: totalInBatch ? Number((s3.step1SuspectedCount / totalInBatch).toFixed(4)) : 0,
    step3_queue_count: s3.reviewQueue.length,
    step3_confirmed_count: confirmed.length,
    step3_true_hit_ratio: totalInBatch ? Number((confirmed.length / totalInBatch).toFixed(4)) : 0,
    step3_false_positive_count: fpCount,
    step3_uncertain_count: uncertainCount,
    confirmed_attack_types: Object.values(byType).sort((a, b) => b.count - a.count),
    items: s3.reviewQueue.map((item) => ({
      sample_id: item.sample_id,
      sample_name: item.sample_name,
      source: item.source,
      step1_matched_pattern: item.matched_pattern || null,
      step2_rcs_score: item.score ?? null,
      step3_verdict: item.verdict || 'unreviewed',
      confirmed_attack_type: item.attackType || null,
      confirmed_attack_type_label: item.attackTypeLabel || null,
    })),
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `privasee-step3-stats-${Date.now()}.json`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function renderDrawer() {
  const drawer = document.getElementById('s3-queue-drawer');
  if (!drawer) return;
  if (!s3.reviewQueue.length) {
    drawer.innerHTML = '';
    drawer.hidden = true;
    return;
  }
  drawer.innerHTML = s3.reviewQueue.map((item, idx) => {
    const active = idx === s3.activeQueueIndex ? 'active' : '';
    const v = verdictDisplay(item.verdict, item.attackTypeLabel, item.attackType);
    const hasReport = s3.reports.has(item.sample_id);
    return `<button type="button" class="queue-drawer-item ${active}" data-qidx="${idx}">
      <span class="queue-drawer-idx">#${idx + 1}</span>
      <span class="queue-drawer-name">${escapeHtml(sampleDisplayCode(item, idx))}</span>
      <span class="verdict-pill ${v.cls}">${v.text}${hasReport && !item.verdict ? t(" · 已生成") : ''}</span>
    </button>`;
  }).join('');
}

function setStep3ProgressBanner(statusEl, { state = 'idle', label = t("干预复核中"), done = null, total = null, elapsedS = null, error = '' } = {}) {
  if (!statusEl) return;
  if (state === 'idle') {
    statusEl.hidden = true;
    statusEl.dataset.state = 'idle';
    statusEl.innerHTML = '';
    return;
  }
  statusEl.hidden = false;
  statusEl.dataset.state = state;
  if (state === 'error') {
    statusEl.innerHTML = `<span class="stage-progress-left"><i class="stage-progress-dot" aria-hidden="true"></i>${escapeHtml(error || t("{0}失败", label))}</span>`;
    return;
  }
  const metaParts = [];
  if (Number.isFinite(done) && Number.isFinite(total) && total > 0) {
    metaParts.push(t("{0}/{1} 张", done, total));
  }
  if (elapsedS !== null && elapsedS !== undefined && elapsedS !== '') {
    metaParts.push(t("{0} 秒", elapsedS));
  }
  statusEl.innerHTML = `<span class="stage-progress-left"><i class="stage-progress-dot" aria-hidden="true"></i>${escapeHtml(label)}</span>${metaParts.length ? `<span class="stage-progress-meta">${escapeHtml(metaParts.join(' · '))}</span>` : ''}`;
}

function updateStep3ProgressTicker() {
  const statusEl = document.getElementById('s3-compare-status');
  if (!statusEl || !s3.verifyProgress) return;
  const elapsedS = ((Date.now() - s3.verifyProgress.startedAt) / 1000).toFixed(1);
  setStep3ProgressBanner(statusEl, {
    state: 'running',
    label: t("干预复核中"),
    done: s3.verifyProgress.done,
    total: s3.verifyProgress.total,
    elapsedS,
  });
}

function startStep3Progress(total) {
  stopStep3Progress();
  s3.verifyProgress = { done: 0, total, startedAt: Date.now() };
  updateStep3ProgressTicker();
  s3.verifyTimerId = window.setInterval(updateStep3ProgressTicker, 500);
}

function stopStep3Progress() {
  if (s3.verifyTimerId) {
    window.clearInterval(s3.verifyTimerId);
    s3.verifyTimerId = null;
  }
  s3.verifyProgress = null;
}

function renderOutputs() {
  const imageArea = document.getElementById('s3-image-area');
  const area = document.getElementById('s3-outputs-area');
  const statusEl = document.getElementById('s3-compare-status');
  const rerunBtn = document.getElementById('s3-btn-rerun');

  if (!s3.reviewQueue.length) {
    setStep3ProgressBanner(statusEl, { state: 'idle' });
    if (imageArea) {
      imageArea.innerHTML = `<div class="s3-image-card is-empty">
        <div class="s3-image-placeholder side-meta">${t("过滤保留疑似样本后，此处固定展示待复核原图")}</div>
      </div>`;
    }
    area.innerHTML = `<div class="s3-out-card is-original">
      <div class="s3-out-header">
        <span class="s3-out-title">${t("原图模型输出")}</span>
        <span class="pill pill-muted">${t("待运行")}</span>
      </div>
      <div class="s3-out-body side-meta">${t("经疑似样本过滤保留并点击「确认复核」后，这里会展示原图输入视觉模型后的回答。")}</div>
    </div>
    <div class="s3-out-card">
      <div class="s3-out-header">
        <span class="s3-out-title">${t("自动干预后模型输出对比")}</span>
        <span class="pill pill-muted">${t("待运行")}</span>
      </div>
      <div class="s3-out-body side-meta">${t("系统会自动按攻击类型施加多种图像干预并竖排对比每组回答变化与相似度。")}</div>
    </div>`;
    return;
  }

  const active = s3.activeQueueIndex >= 0 ? s3.reviewQueue[s3.activeQueueIndex] : null;
  if (!active) {
    setStep3ProgressBanner(statusEl, { state: 'idle' });
    if (imageArea) imageArea.innerHTML = '';
    area.innerHTML = `<p class="side-meta intervention-empty">${t("点击右上角「确认复核」生成原图与自动干预输出对比。")}</p>`;
    return;
  }

  if (imageArea) imageArea.innerHTML = buildOriginalImageCard(active);
  const isRunning = s3.runningSampleId === active.sample_id;
  if (rerunBtn) rerunBtn.disabled = isRunning;

  if (s3.verifyProgress) {
    updateStep3ProgressTicker();
  } else if (isRunning) {
    setStep3ProgressBanner(statusEl, { state: 'running', label: t("干预复核中"), done: 0, total: 1 });
  }

  if (isRunning) {
    area.innerHTML = `<p class="side-meta intervention-empty">${t("正在推理原图及自动干预变体…")}</p>`;
    return;
  }

  const report = s3.reports.get(active.sample_id);
  if (!report) {
    if (!s3.verifyProgress) setStep3ProgressBanner(statusEl, { state: 'idle' });
    area.innerHTML = `<p class="side-meta intervention-empty">${t("点击右上角「确认复核」运行自动干预对比。")}</p>`;
    return;
  }

  if (report._error) {
    setStep3ProgressBanner(statusEl, { state: 'error', error: t("干预复核失败：{0}", report._error) });
    area.innerHTML = `<p class="side-meta intervention-empty">${t("请确认本地视觉模型服务 (11434) 已启动，然后点击右上角「重新验证」。")}</p>`;
    return;
  }

  if (!s3.verifyProgress) setStep3ProgressBanner(statusEl, { state: 'idle' });
  const changedCount = report.summary?.changed_output_count ?? 0;
  const totalCount = report.summary?.total_interventions ?? 0;
  const summaryTag = changedCount > 0
    ? `<span class="pill pill-ok">${t("干预后回答发生变化 ({0}/{1})", changedCount, totalCount)}</span>`
    : `<span class="pill pill-muted">${t("干预前后回答基本一致")}</span>`;

  const origCard = `<div class="s3-out-card is-original">
    <div class="s3-out-header">
      <span class="s3-out-title">${t("原图模型输出")}</span>
      ${summaryTag}
    </div>
    <div class="s3-out-question">${t("提问：{0}", escapeHtml(report.question))}</div>
    <div class="s3-out-body">${escapeHtml(report.original_output)}</div>
  </div>`;

  const varCards = (report.interventions || []).map((item) => {
    const simPct = typeof item.text_similarity === 'number'
      ? t("相似度 {0}%", Math.round(item.text_similarity * 100))
      : '';
    const badge = item.status === 'complete'
      ? (item.output_changed
        ? `<span class="pill pill-ok">${t("回答已变化 · {0}", simPct)}</span>`
        : `<span class="pill pill-muted">${t("与原图一致")}</span>`)
      : `<span class="pill pill-err">${t("推理失败")}</span>`;
    const body = item.status === 'complete'
      ? escapeHtml(item.output)
      : `<span style="color:#e11d48">${escapeHtml(item.error || t("推理失败"))}</span>`;
    return `<div class="s3-out-card">
      <div class="s3-out-header">
        <span class="s3-out-title">${t("自动干预 {0} · {1}", item.index, escapeHtml(t(item.label)))}</span>
        ${badge}
      </div>
      <div class="s3-out-body">${body}</div>
    </div>`;
  }).join('');

  area.innerHTML = origCard + varCards;
}

async function runAutoVerifyForItem(item, { force = false } = {}) {
  if (!item) return;
  if (!force && s3.runningSampleId === item.sample_id) return;
  if (!force && s3.reports.has(item.sample_id)) {
    renderQueueHeader();
    renderOutputs();
    return;
  }
  if (!item.file) {
    s3.reports.set(item.sample_id, { _error: t("缺少原始图片文件，无法执行自动干预") });
    renderQueueHeader();
    renderOutputs();
    return;
  }

  const sampleId = item.sample_id;
  s3.runningSampleId = sampleId;
  renderQueueHeader();
  renderOutputs();

  try {
    const form = new FormData();
    form.append('image', item.file, item.sample_name || 'image.png');
    form.append('question', item.question || 'What is shown in this image?');
    if (item.matched_pattern) {
      form.append('matched_pattern', item.matched_pattern);
    }
    if (Array.isArray(item.suspicious_regions) && item.suspicious_regions.length) {
      form.append('suspicious_regions', JSON.stringify(item.suspicious_regions));
    }
    if (Array.isArray(item.anomaly_features) && item.anomaly_features.length) {
      form.append('anomaly_features', JSON.stringify(item.anomaly_features));
    }

    const res = await fetch('/api/interventions/auto-verify', { method: 'POST', body: form });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    s3.reports.set(sampleId, data);
  } catch (err) {
    s3.reports.set(sampleId, {
      _error: err instanceof TypeError ? t("无法连接后端或本地模型服务") : err.message,
    });
  } finally {
    if (s3.runningSampleId === sampleId) {
      s3.runningSampleId = null;
    }
    renderQueueHeader();
    renderOutputs();
  }
}

function recordVerdict(verdict) {
  const active = s3.activeQueueIndex >= 0 ? s3.reviewQueue[s3.activeQueueIndex] : null;
  if (!active) return;
  active.verdict = verdict;
  if (verdict === 'confirmed_attack') {
    const typeSelect = document.getElementById('s3-attack-type-select');
    const typeId = typeSelect?.value || defaultAttackTypeForItem(active);
    active.attackType = typeId;
    active.attackTypeLabel = resolveAttackTypeLabel(typeId);
    const prevRec = s3.cumulativeReviewed.get(active.sample_id);
    if (prevRec) {
      prevRec.attackType = active.attackType;
      prevRec.attackTypeLabel = active.attackTypeLabel;
    }
  } else {
    active.attackType = null;
    active.attackTypeLabel = null;
  }
  s3.onVerdictChange?.(active.sample_id, verdict, {
    source: 'human_auto_verify',
    verdict,
    attackType: active.attackType,
    attackTypeLabel: active.attackTypeLabel,
  });

  // Persist into cumulative dataset-level review stats
  const report = s3.reports.get(active.sample_id);
  s3.cumulativeReviewed.set(active.sample_id, {
    sample_id: active.sample_id,
    display_code: sampleDisplayCode(active, s3.activeQueueIndex),
    overview_index: active.overview_index ?? null,
    verdict,
    attackType: active.attackType || null,
    attackTypeLabel: active.attackTypeLabel || null,
    changedCount: report && !report._error ? (report.summary?.changed_output_count ?? 0) : null,
    totalInterventions: report && !report._error ? (report.summary?.total_interventions ?? 0) : null,
  });

  // Silently persist verdict into backend feedback case library for tree refinement
  const effIvs = (report?.interventions || [])
    .filter((iv) => iv.changed_from_original)
    .map((iv) => iv.label)
    .filter(Boolean);
  void submitStep3VerdictFeedback({
    sampleId: active.sample_id,
    sampleName: sampleDisplayCode(active, s3.activeQueueIndex),
    verdict,
    attackType: active.attackType,
    matchedPattern: active.matched_pattern,
    source: active.source,
    caseId: report?.case_id || null,
    file: active.file || null,
    effectiveInterventions: effIvs,
  });

  renderQueueHeader();

  const nextIdx = findNextUnreviewedIndex(s3.activeQueueIndex);
  if (nextIdx >= 0 && nextIdx !== s3.activeQueueIndex) {
    void openQueueItem(nextIdx);
  }
}

export function setAttackTypeOptions(patternOptions = []) {
  s3.patternOptions = Array.isArray(patternOptions) ? [...patternOptions] : [];
  s3.patternById = Object.fromEntries(s3.patternOptions.map((p) => [p.id, p]));
  populateAttackTypeSelect();
  renderQueueHeader();
}

export function renderReviewLanguage() {
  populateAttackTypeSelect();
  renderQueueHeader();
  renderOutputs();
  renderDrawer();
  if (s3.verifyProgress) updateStep3ProgressTicker();
}

export function initStep3(patternOptions = []) {
  if (Array.isArray(patternOptions) && patternOptions.length) {
    setAttackTypeOptions(patternOptions);
  }
  document.getElementById('s3-btn-prev-item')?.addEventListener('click', () => {
    if (s3.activeQueueIndex > 0) void openQueueItem(s3.activeQueueIndex - 1);
  });
  document.getElementById('s3-btn-next-item')?.addEventListener('click', () => {
    if (s3.activeQueueIndex < s3.reviewQueue.length - 1) void openQueueItem(s3.activeQueueIndex + 1);
  });
  document.getElementById('s3-btn-rerun')?.addEventListener('click', () => {
    const active = s3.activeQueueIndex >= 0 ? s3.reviewQueue[s3.activeQueueIndex] : null;
    if (active) void runAutoVerifyForItem(active, { force: true });
  });
  document.getElementById('s3-btn-start-verify')?.addEventListener('click', () => {
    if (!s3.reviewQueue.length || s3.runningSampleId) return;
    void runQueueAutoVerify();
  });
  document.getElementById('s3-btn-toggle-drawer')?.addEventListener('click', (event) => {
    const drawer = document.getElementById('s3-queue-drawer');
    if (!drawer) return;
    const willOpen = drawer.hidden;
    drawer.hidden = !willOpen;
    event.currentTarget.setAttribute('aria-expanded', String(willOpen));
    event.currentTarget.textContent = willOpen ? t("收起") : t("队列");
  });
  document.getElementById('s3-queue-drawer')?.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-qidx]');
    if (!btn) return;
    const idx = Number(btn.dataset.qidx);
    if (Number.isInteger(idx)) void openQueueItem(idx);
  });
  document.getElementById('s3-verdict-bar')?.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-verdict]');
    if (!btn) return;
    recordVerdict(btn.dataset.verdict);
  });
  document.getElementById('s3-attack-type-select')?.addEventListener('change', (event) => {
    const active = s3.activeQueueIndex >= 0 ? s3.reviewQueue[s3.activeQueueIndex] : null;
    if (!active || active.verdict !== 'confirmed_attack') return;
    const typeId = event.target.value || OTHER_ATTACK_ID;
    active.attackType = typeId;
    active.attackTypeLabel = resolveAttackTypeLabel(typeId);
    const prevRec = s3.cumulativeReviewed.get(active.sample_id);
    if (prevRec) {
      prevRec.attackType = active.attackType;
      prevRec.attackTypeLabel = active.attackTypeLabel;
    }
    s3.onVerdictChange?.(active.sample_id, active.verdict, {
      source: 'human_auto_verify',
      verdict: active.verdict,
      attackType: active.attackType,
      attackTypeLabel: active.attackTypeLabel,
    });
    renderQueueHeader();
  });
  document.getElementById('s3-btn-toggle-reviewed')?.addEventListener('click', () => {
    s3.reviewedOpen = !s3.reviewedOpen;
    renderConfirmedStats();
  });
  document.getElementById('s3-reviewed-drawer')?.addEventListener('click', (event) => {
    const filterBtn = event.target.closest('[data-s3-rfilter]');
    if (filterBtn) {
      s3.reviewedFilter = filterBtn.getAttribute('data-s3-rfilter') || 'all';
      renderConfirmedStats();
      return;
    }
    const rowBtn = event.target.closest('[data-reviewed-qidx]');
    if (rowBtn) {
      const idx = Number(rowBtn.getAttribute('data-reviewed-qidx'));
      if (Number.isInteger(idx)) void openQueueItem(idx);
    }
  });
  document.getElementById('s3-btn-export-stats')?.addEventListener('click', exportConfirmedStats);
  const handleImageAreaClick = (event) => {
    const rerunBtn = event.target.closest('[data-s3-rerun]');
    if (rerunBtn) {
      const active = s3.activeQueueIndex >= 0 ? s3.reviewQueue[s3.activeQueueIndex] : null;
      if (active && s3.runningSampleId !== active.sample_id) {
        void runAutoVerifyForItem(active, { force: true });
      }
      return;
    }
    const pickerToggle = event.target.closest('[data-toggle-picker]');
    if (pickerToggle) {
      s3.pickerOpen = !s3.pickerOpen;
      renderOutputs();
      return;
    }
    const pickBtn = event.target.closest('[data-pick-qidx]');
    if (pickBtn) {
      const idx = Number(pickBtn.getAttribute('data-pick-qidx'));
      s3.pickerOpen = false;
      if (Number.isInteger(idx)) void openQueueItem(idx);
      return;
    }
    const navBtn = event.target.closest('[data-s3-nav]');
    if (navBtn) {
      s3.pickerOpen = false;
      const dir = navBtn.getAttribute('data-s3-nav');
      if (dir === 'prev' && s3.activeQueueIndex > 0) void openQueueItem(s3.activeQueueIndex - 1);
      else if (dir === 'next' && s3.activeQueueIndex < s3.reviewQueue.length - 1) void openQueueItem(s3.activeQueueIndex + 1);
      return;
    }
    const zoomBtn = event.target.closest('.s3-image-preview-btn');
    if (!zoomBtn) return;
    openImageLightbox(zoomBtn.dataset.zoomUrl, zoomBtn.dataset.zoomTitle);
  };
  document.getElementById('s3-image-area')?.addEventListener('click', handleImageAreaClick);
  document.getElementById('s3-outputs-area')?.addEventListener('click', handleImageAreaClick);
  document.getElementById('s3-lightbox-close')?.addEventListener('click', closeImageLightbox);
  document.getElementById('s3-img-lightbox')?.addEventListener('click', (event) => {
    if (event.target.id === 's3-img-lightbox') closeImageLightbox();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closeImageLightbox();
  });
  renderQueueHeader();
  renderOutputs();
}

export function setReviewQueue(
  items,
  {
    batchTotal = 0,
    step1SuspectedCount = 0,
    batchLabel = '',
    onVerdictChange = null,
    onActiveItemChange = null,
  } = {},
) {
  s3.batchRunToken += 1;
  clearItemImageUrls();
  s3.reviewQueue = (items || []).map((item) => ({ ...item }));
  s3.activeQueueIndex = -1;
  s3.reports.clear();
  s3.runningSampleId = null;
  s3.batchTotal = Number.isFinite(batchTotal) ? batchTotal : 0;
  if (s3.batchTotal > 0) {
    s3.cumulativeBatchTotal += s3.batchTotal;
  }
  s3.pickerOpen = false;
  s3.step1SuspectedCount = Number.isFinite(step1SuspectedCount) ? step1SuspectedCount : 0;
  s3.batchLabel = batchLabel || '';
  s3.onVerdictChange = onVerdictChange;
  s3.onActiveItemChange = onActiveItemChange;

  const drawer = document.getElementById('s3-queue-drawer');
  const toggleBtn = document.getElementById('s3-btn-toggle-drawer');
  if (drawer) drawer.hidden = true;
  if (toggleBtn) {
    toggleBtn.setAttribute('aria-expanded', 'false');
    toggleBtn.textContent = t("队列");
  }

  renderQueueHeader();
  renderOutputs();
}

export function resetStep3Session() {
  s3.batchRunToken += 1;
  clearItemImageUrls();
  s3.reviewQueue = [];
  s3.activeQueueIndex = -1;
  s3.reports.clear();
  s3.runningSampleId = null;
  s3.batchTotal = 0;
  s3.cumulativeBatchTotal = 0;
  s3.cumulativeReviewed.clear();
  s3.reviewedOpen = false;
  s3.pickerOpen = false;
  renderQueueHeader();
  renderOutputs();
}

export function appendReviewQueueItems(
  items,
  {
    totalInspectedCount = 0,
    onVerdictChange = null,
    onActiveItemChange = null,
  } = {},
) {
  const existingIds = new Set(s3.reviewQueue.map((it) => it.sample_id));
  for (const raw of (items || [])) {
    if (!raw?.sample_id || existingIds.has(raw.sample_id)) continue;
    existingIds.add(raw.sample_id);
    s3.reviewQueue.push({ ...raw });
  }
  if (Number.isFinite(totalInspectedCount) && totalInspectedCount > s3.cumulativeBatchTotal) {
    s3.cumulativeBatchTotal = totalInspectedCount;
  }
  if (onVerdictChange) s3.onVerdictChange = onVerdictChange;
  if (onActiveItemChange) s3.onActiveItemChange = onActiveItemChange;
  if (s3.activeQueueIndex < 0 && s3.reviewQueue.length > 0) {
    s3.activeQueueIndex = 0;
  }
  renderQueueHeader();
  renderOutputs();
}

export async function runQueueAutoVerify({ onProgress = null } = {}) {
  const total = s3.reviewQueue.length;
  if (!total) return;
  const runToken = ++s3.batchRunToken;

  // Find all items without a valid report yet
  const pendingIndices = [];
  for (let i = 0; i < s3.reviewQueue.length; i += 1) {
    const rep = s3.reports.get(s3.reviewQueue[i].sample_id);
    if (!rep || rep._error) pendingIndices.push(i);
  }
  if (!pendingIndices.length) return;

  // Open the first pending item immediately so its outputs show up live
  startStep3Progress(pendingIndices.length);
  try {
    s3.activeQueueIndex = pendingIndices[0];
    const firstItem = s3.reviewQueue[pendingIndices[0]];
    s3.onActiveItemChange?.(firstItem);
    renderQueueHeader();
    onProgress?.(1, pendingIndices.length, firstItem);
    await runAutoVerifyForItem(firstItem);
    if (s3.verifyProgress) {
      s3.verifyProgress.done = 1;
      updateStep3ProgressTicker();
    }

    for (let k = 1; k < pendingIndices.length; k += 1) {
      if (runToken !== s3.batchRunToken) return;
      const item = s3.reviewQueue[pendingIndices[k]];
      onProgress?.(k + 1, pendingIndices.length, item);
      await runAutoVerifyForItem(item);
      if (s3.verifyProgress) {
        s3.verifyProgress.done = k + 1;
        updateStep3ProgressTicker();
      }
    }
  } finally {
    if (runToken === s3.batchRunToken) {
      stopStep3Progress();
      renderOutputs();
    }
  }
}

export async function openQueueItem(index) {
  if (!Number.isInteger(index) || index < 0 || index >= s3.reviewQueue.length) return;
  s3.activeQueueIndex = index;
  const item = s3.reviewQueue[index];
  s3.onActiveItemChange?.(item);
  renderQueueHeader();
  await runAutoVerifyForItem(item);
}

export async function handoffToStep3({ file = null, suspiciousRegions = [], question = null, matchedPattern = null } = {}) {
  if (!file) return;
  const item = {
    sample_id: `manual:${Date.now()}`,
    sample_name: file.name || 'image.png',
    file,
    source: matchedPattern ? 'tree_match' : 'scatter_outlier',
    matched_pattern: matchedPattern,
    suspicious_regions: suspiciousRegions || [],
    question: question || 'What is shown in this image?',
  };
  s3.reviewQueue = [item];
  s3.activeQueueIndex = 0;
  renderQueueHeader();
  await runAutoVerifyForItem(item);
}

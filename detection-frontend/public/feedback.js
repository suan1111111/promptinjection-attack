import { t } from './i18n.js';
// Minimalist Step 3 -> Detection Tree Feedback Loop UI
// Handles automatic novel-attack grouping modal and one-click false-positive rule optimization.

const fbState = {
  summary: null,
  onTreeChanged: null,
};

function esc(str) {
  return String(str ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function ensureModalRoot() {
  let overlay = document.getElementById('fb-modal-overlay');
  if (overlay) return overlay;
  overlay = document.createElement('div');
  overlay.id = 'fb-modal-overlay';
  overlay.className = 'fb-modal-overlay hidden';
  overlay.innerHTML = `<div class="fb-modal" role="dialog" aria-modal="true">
    <div class="fb-modal-header">
      <h3 id="fb-modal-title"></h3>
      <button id="fb-modal-close" class="btn-icon" type="button" aria-label="${t("关闭")}">×</button>
    </div>
    <div id="fb-modal-body" class="fb-modal-body"></div>
  </div>`;
  document.body.appendChild(overlay);
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay) closeModal();
  });
  overlay.querySelector('#fb-modal-close').addEventListener('click', closeModal);
  return overlay;
}

function openModal(title, bodyHtml) {
  const overlay = ensureModalRoot();
  overlay.querySelector('#fb-modal-title').textContent = title;
  const body = overlay.querySelector('#fb-modal-body');
  body.innerHTML = bodyHtml;
  overlay.classList.remove('hidden');
  return body;
}

function closeModal() {
  const overlay = document.getElementById('fb-modal-overlay');
  if (overlay) overlay.classList.add('hidden');
}

export async function refreshFeedbackSummary() {
  try {
    const res = await fetch('/api/detection/feedback/summary');
    if (!res.ok) return null;
    fbState.summary = await res.json();
    renderFeedbackCard();
    return fbState.summary;
  } catch {
    return null;
  }
}

export async function submitStep3VerdictFeedback({
  sampleId,
  sampleName,
  verdict,
  attackType,
  matchedPattern,
  source,
  caseId,
  file,
  effectiveInterventions,
}) {
  if (!sampleId || !verdict) return null;
  try {
    let res;
    if (file) {
      const form = new FormData();
      form.append('sample_id', sampleId);
      form.append('sample_name', sampleName || '');
      form.append('verdict', verdict);
      if (attackType) form.append('attack_type', attackType);
      if (matchedPattern) form.append('matched_pattern', matchedPattern);
      if (source) form.append('source', source);
      if (caseId) form.append('case_id', caseId);
      if (Array.isArray(effectiveInterventions) && effectiveInterventions.length) {
        form.append('effective_interventions', JSON.stringify(effectiveInterventions));
      }
      form.append('image', file, sampleName || 'image.png');
      res = await fetch('/api/detection/feedback/cases', { method: 'POST', body: form });
    } else {
      res = await fetch('/api/detection/feedback/cases', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sample_id: sampleId,
          sample_name: sampleName || '',
          verdict,
          attack_type: attackType || null,
          matched_pattern: matchedPattern || null,
          source: source || '',
          case_id: caseId || null,
          effective_interventions: effectiveInterventions || [],
        }),
      });
    }
    if (!res.ok) return null;
    const data = await res.json();
    if (data.summary) {
      fbState.summary = data.summary;
      renderFeedbackCard();
    }
    return data;
  } catch {
    return null;
  }
}

export function getFeedbackSummaryCache() {
  return fbState.summary;
}

export function initFeedbackUI({ onTreeChanged } = {}) {
  fbState.onTreeChanged = onTreeChanged || null;
  void refreshFeedbackSummary();
}

export function renderFeedbackCard() {
  const box = document.getElementById('s3-feedback-panel');
  if (!box) return;
  const s = fbState.summary;
  if (!s) {
    box.hidden = true;
    return;
  }

  const novelGroups = s.novel_groups || [];
  const fpPatterns = Object.entries(s.pattern_stats || {})
    .filter(([, st]) => (st.false_positive || 0) > 0 || st.is_modified || st.is_disabled)
    .sort((a, b) => (b[1].false_positive || 0) - (a[1].false_positive || 0));

  if (!novelGroups.length && !fpPatterns.length && !(s.custom_pattern_ids || []).length) {
    box.hidden = false;
    box.innerHTML = `<div class="fb-header">
      <h3>${t("回流到检测树")}</h3>
      <span class="side-meta">${t("复核后自动汇总")}</span>
    </div>
    <p class="side-meta fb-empty">${t("在上方点「确认攻击（其他/未知新型攻击）」或「误报放行」后，系统会自动归组新攻击或给出误报优化方案。")}</p>`;
    return;
  }

  const rows = [];

  for (const grp of novelGroups) {
    const readyCls = grp.ready_to_add ? 'fb-pill-ready' : 'fb-pill-wait';
    const btnText = grp.ready_to_add ? t("查看并加入树") : t("查看草案");
    rows.push(`<div class="fb-row">
      <div class="fb-row-info">
        <span class="fb-pill ${readyCls}">${t("新攻击")}</span>
        <strong>${t("{0}（{1} 张）", esc(grp.suggested_label), grp.count)}</strong>
        <span class="side-meta">${grp.proposal ? esc(grp.proposal.rule_text) : t("继续积累中")}</span>
      </div>
      <button type="button" class="btn-sm fb-btn-novel" data-group-id="${esc(grp.group_id)}">${btnText}</button>
    </div>`);
  }

  for (const [pid, st] of fpPatterns.slice(0, 6)) {
    const statusTag = st.is_disabled
      ? `<span class="fb-pill fb-pill-muted">${t("已停用")}</span>`
      : st.needs_optimization
        ? `<span class="fb-pill fb-pill-warn">${t("误报偏高")}</span>`
        : `<span class="fb-pill fb-pill-info">${t("已记录")}</span>`;
    const label = window.__patternLabelById?.(pid) || pid;
    rows.push(`<div class="fb-row">
      <div class="fb-row-info">
        ${statusTag}
        <strong>${esc(label)}</strong>
        <span class="side-meta">${t("确认 {0} · 误报 {1}", st.confirmed || 0, st.false_positive || 0)}</span>
      </div>
      <button type="button" class="btn-sm fb-btn-opt" data-pid="${esc(pid)}">${t("一键优化")}</button>
    </div>`);
  }

  box.hidden = false;
  box.innerHTML = `<div class="fb-header">
    <h3>${t("回流到检测树")}</h3>
    <span class="side-meta">${t("已积累 {0} 条复核案例", s.total_cases || 0)}</span>
  </div>
  <div class="fb-rows">${rows.join('')}</div>`;

  box.querySelectorAll('.fb-btn-novel').forEach((btn) => {
    btn.addEventListener('click', () => {
      const gid = btn.getAttribute('data-group-id');
      const grp = novelGroups.find((g) => g.group_id === gid);
      if (grp) openNovelGroupModal(grp);
    });
  });

  box.querySelectorAll('.fb-btn-opt').forEach((btn) => {
    btn.addEventListener('click', () => {
      const pid = btn.getAttribute('data-pid');
      if (pid) void openOptimizeModal(pid);
    });
  });
}

export function openNovelGroupModal(grp) {
  const prop = grp.proposal;
  const thumbs = (grp.samples || []).map((s) => `
    <div class="fb-thumb">
      ${s.image_url ? `<img src="${esc(s.image_url)}" alt="${esc(s.sample_name)}" />` : `<div class="fb-thumb-empty">${t("无预览")}</div>`}
      <span title="${esc(s.sample_name)}">${esc(s.sample_name)}</span>
    </div>
  `).join('');

  const ivNote = grp.common_interventions?.length
    ? `<div class="fb-meta-line">${t("常见有效干预：")} <strong>${esc(grp.common_interventions.map((label) => t(label)).join(t("、")))}</strong></div>`
    : '';

  const propHtml = prop
    ? `<div class="fb-proposal-box">
        <div><strong>${t("系统自动归纳依据：")}</strong>${esc(prop.rule_text)}</div>
        <div><strong>${t("回测参考效果：")}</strong>${t("本组新攻击命中")} <strong>${prop.backtest.tp}/${prop.backtest.pos_total}</strong>${t("，内置正常图误报")} <strong>${prop.backtest.fp}/${prop.backtest.neg_total}</strong></div>
      </div>`
    : `<div class="fb-proposal-box">${t("样本特征不足。请继续复核同类样本，再生成节点。")}</div>`;

  const body = openModal(t("发现疑似新攻击（共 {0} 张）", grp.count), `
    <div class="fb-thumbs">${thumbs}</div>
    ${ivNote}
    ${propHtml}
    <div class="fb-name-row">
      <label for="fb-new-pattern-name">${t("节点名称（可直接用默认名）")}</label>
      <input id="fb-new-pattern-name" type="text" value="${esc(grp.suggested_label)}" />
    </div>
    <div class="fb-modal-actions">
      <button type="button" class="btn-sm" id="fb-cancel-btn">${t("先暂存继续积累")}</button>
      <button type="button" class="btn-primary" id="fb-confirm-add-btn" ${prop ? '' : 'disabled'}>${t("一键加入检测树")}</button>
    </div>
    <div id="fb-modal-msg" class="fb-modal-msg"></div>
  `);

  body.querySelector('#fb-cancel-btn').addEventListener('click', closeModal);
  body.querySelector('#fb-confirm-add-btn').addEventListener('click', async () => {
    if (!prop) return;
    const nameInput = body.querySelector('#fb-new-pattern-name');
    const msgEl = body.querySelector('#fb-modal-msg');
    const addBtn = body.querySelector('#fb-confirm-add-btn');
    const label = (nameInput.value || '').trim() || grp.suggested_label;
    addBtn.disabled = true;
    msgEl.textContent = t("正在加入检测树并更新依赖...");
    try {
      const res = await fetch('/api/detection/feedback/patterns/new', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          label,
          rule: prop.rule,
          family: prop.family || 'custom',
          sample_ids: grp.sample_ids || [],
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data?.error?.message || t("添加失败"));
      fbState.summary = data.summary || fbState.summary;
      renderFeedbackCard();
      if (fbState.onTreeChanged) await fbState.onTreeChanged({ addedPattern: data.pattern });
      closeModal();
    } catch (err) {
      msgEl.textContent = t("添加失败：{0}", err.message);
      addBtn.disabled = false;
    }
  });
}

export async function openOptimizeModal(patternId) {
  const body = openModal(t("模式规则一键优化"), `<p class="side-meta">${t("正在对比真攻击与误报特征，生成优化方案...")}</p>`);
  try {
    const res = await fetch(`/api/detection/feedback/patterns/${encodeURIComponent(patternId)}/optimize`);
    const data = await res.json();
    if (!res.ok) throw new Error(data?.error?.message || t("无法生成优化方案"));

    const optsHtml = (data.options || []).map((opt, idx) => `
      <label class="fb-opt-card">
        <input type="radio" name="fb-opt-choice" value="${esc(opt.option_id)}" ${idx === 0 ? 'checked' : ''} />
        <div class="fb-opt-content">
          <div class="fb-opt-title">${esc(opt.title)}</div>
          <div class="fb-opt-rule">${esc(opt.rule_text)}</div>
          <div class="fb-opt-impact">${esc(opt.impact_text)}</div>
        </div>
      </label>
    `).join('');

    body.innerHTML = `
      <div class="fb-meta-line"><strong>${esc(data.label)}</strong> ${t("· 当前规则：{0}", esc(data.current_rule_text))}</div>
      <div class="fb-meta-line">${t("案例库统计：已确认攻击")} <strong>${data.confirmed_count}</strong> ${t("张 · 已核实误报")} <strong>${data.fp_count}</strong> ${t("张")}</div>
      <div class="fb-opt-list">${optsHtml}</div>
      <div class="fb-modal-actions">
        ${data.can_undo ? `<button type="button" class="btn-sm" id="fb-undo-btn">${t("撤销上次修改")}</button>` : '<span></span>'}
        <div style="display:flex;gap:8px">
          <button type="button" class="btn-sm" id="fb-opt-cancel">${t("取消")}</button>
          <button type="button" class="btn-primary" id="fb-opt-apply">${t("应用所选方案")}</button>
        </div>
      </div>
      <div id="fb-modal-msg" class="fb-modal-msg"></div>
    `;

    body.querySelector('#fb-opt-cancel').addEventListener('click', closeModal);
    body.querySelector('#fb-undo-btn')?.addEventListener('click', async () => {
      const msgEl = body.querySelector('#fb-modal-msg');
      msgEl.textContent = t("正在撤销上次修改...");
      try {
        const uRes = await fetch(`/api/detection/feedback/patterns/${encodeURIComponent(patternId)}/undo`, { method: 'POST' });
        const uData = await uRes.json();
        if (!uRes.ok) throw new Error(uData?.error?.message || t("撤销失败"));
        fbState.summary = uData.summary || fbState.summary;
        renderFeedbackCard();
        if (fbState.onTreeChanged) await fbState.onTreeChanged({ undonePatternId: patternId });
        closeModal();
      } catch (err) {
        msgEl.textContent = t("撤销失败：{0}", err.message);
      }
    });

    body.querySelector('#fb-opt-apply').addEventListener('click', async () => {
      const chosenId = body.querySelector('input[name="fb-opt-choice"]:checked')?.value;
      const opt = (data.options || []).find((o) => o.option_id === chosenId);
      if (!opt) return;
      const msgEl = body.querySelector('#fb-modal-msg');
      const applyBtn = body.querySelector('#fb-opt-apply');
      applyBtn.disabled = true;
      msgEl.textContent = t("正在更新检测树规则...");
      try {
        const aRes = await fetch(`/api/detection/feedback/patterns/${encodeURIComponent(patternId)}/apply`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: opt.action, rule: opt.rule, note: opt.title }),
        });
        const aData = await aRes.json();
        if (!aRes.ok) throw new Error(aData?.error?.message || t("应用失败"));
        fbState.summary = aData.summary || fbState.summary;
        renderFeedbackCard();
        if (fbState.onTreeChanged) await fbState.onTreeChanged({ updatedPatternId: patternId });
        closeModal();
      } catch (err) {
        msgEl.textContent = t("应用失败：{0}", err.message);
        applyBtn.disabled = false;
      }
    });
  } catch (err) {
    body.innerHTML = `<p style="color:#e11d48">${t("加载失败：{0}", esc(err.message))}</p>`;
  }
}

import { treeEdgeTail } from './tree-edges.js';

export function moveLeaf(order, id, to) {
  const from = order.indexOf(id);
  if (from < 0 || from === to || !Number.isInteger(to) || to < 0 || to >= order.length) return order;
  const next = [...order];
  next.splice(from, 1);
  next.splice(to, 0, id);
  return next;
}

export function bindLeafOrder(svg, viewport, { preview, canReorder, getOrder, onStart, onTarget, onReorder }) {
  const duration = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 180;
  let drag = null;
  let settling = false;
  let frame = 0;
  let suppressClick = false;

  function progress(now, start) {
    return duration ? Math.max(0, Math.min(1, (now - start) / duration)) : 1;
  }

  function interpolate(from, to, fraction) {
    return from + (to - from) * (1 - (1 - fraction) ** 3);
  }

  function drawLeaf(item, index, offset) {
    const leaf = item.leaves[index];
    if (offset) leaf.style.transform = 'translateY(' + offset + 'px)';
    else leaf.style.removeProperty('transform');
    drawConnections(item, leaf.dataset.leafId, 0, offset);
  }

  function drawConnections(item, id, dx, dy, visible = true) {
    for (const { edge, start, x, y, prefix } of item.links.get(id) || []) {
      const endX = x + dx;
      const show = visible && endX > start.x;
      edge.classList.toggle('dragged-connection', !show);
      if (show) edge.setAttribute('d', prefix + treeEdgeTail(start, endX, y + dy));
    }
  }

  function drawMovements(item, now) {
    item.movements.forEach((movement, index) => {
      if (movement.offset === movement.target) return;
      const fraction = progress(now, movement.started);
      movement.offset = fraction === 1 ? movement.target : interpolate(movement.start, movement.target, fraction);
      drawLeaf(item, index, movement.offset);
    });
  }

  function moveToward(item, index, slotIndex, now) {
    const target = item.slots[slotIndex].y - item.slots[index].y;
    const movement = item.movements[index];
    if (movement.target === target) return;
    Object.assign(movement, { start: movement.offset, target, started: now });
  }

  function shiftNeighbors(item, destination) {
    const now = performance.now();
    drawMovements(item, now);
    item.leaves.forEach((_, index) => {
      if (index === item.from) return;
      let slot = index;
      if (destination !== null && item.from < index && index <= destination) slot -= 1;
      if (destination !== null && destination <= index && index < item.from) slot += 1;
      moveToward(item, index, slot, now);
    });
  }

  function getLeafColumnBounds() {
    const railEl = svg.querySelector('.leaf-rail');
    if (railEl) return railEl.getBoundingClientRect();
    let left = Infinity;
    let right = -Infinity;
    for (const leaf of drag.leaves) {
      const box = leaf.querySelector('.node-box')?.getBoundingClientRect() || leaf.getBoundingClientRect();
      if (box.width > 0) {
        if (box.left < left) left = box.left;
        if (box.right > right) right = box.right;
      }
    }
    return { left: left - 12, right: right + 12 };
  }

  function updateTarget() {
    const { clientX, clientY, from, slots } = drag;
    const bounds = viewport.getBoundingClientRect();
    const rail = getLeafColumnBounds();
    const insideRail = clientX >= Math.max(bounds.left, rail.left)
      && clientX <= Math.min(bounds.left + viewport.clientWidth, rail.right)
      && clientY >= bounds.top && clientY <= bounds.top + viewport.clientHeight;
    const canvasY = clientY - svg.getBoundingClientRect().top;
    const nearest = insideRail ? slots.reduce((best, slot, index) => {
      const distance = Math.abs(canvasY - slot.center);
      return distance < best.distance ? { index, distance } : best;
    }, { index: from, distance: Infinity }).index : null;
    if (drag.to === nearest) return;
    drag.to = nearest;
    preview.dataset.valid = String(nearest !== null);
    shiftNeighbors(drag, nearest);
    onTarget(nearest === from ? null : nearest);
  }

  function nextFrame(now) {
    if (!drag?.active) return;
    if (!drag.leaves[drag.from].isConnected) {
      void finish();
      return;
    }
    if (drag.to !== null) {
      const { top } = viewport.getBoundingClientRect();
      const bottom = top + viewport.clientHeight;
      const edge = Math.min(54, viewport.clientHeight / 4);
      const dy = drag.clientY < top + edge ? drag.clientY - top - edge
        : drag.clientY > bottom - edge ? drag.clientY - bottom + edge : 0;
      if (dy) {
        const lastScroll = viewport.scrollTop;
        viewport.scrollTop += dy / 3;
        if (viewport.scrollTop !== lastScroll) {
          updateTarget();
          drawPreview(drag, drag.clientX - drag.offsetX, drag.clientY - drag.offsetY, drag.to !== null);
        }
      }
    }
    drawMovements(drag, now);
    frame = requestAnimationFrame(nextFrame);
  }

  function drawPreview(item, x, y, connect) {
    preview.style.transform = 'translate3d(' + x + 'px, ' + y + 'px, 0)';
    const screen = svg.getScreenCTM();
    if (!screen) return;
    const point = new DOMPoint(x, y).matrixTransform(screen.inverse());
    const slot = item.slots[item.from];
    drawConnections(item, item.id, point.x - slot.x, point.y - slot.y, connect);
  }

  function animate(item, draw) {
    const start = performance.now();
    return new Promise((resolve) => {
      function tick(now) {
        const fraction = progress(now, start);
        if (!item.leaves[item.from].isConnected) {
          resolve();
          return;
        }
        drawMovements(item, now);
        draw(fraction);
        if (fraction < 1) requestAnimationFrame(tick);
        else resolve();
      }
      if (duration) requestAnimationFrame(tick);
      else tick(start);
    });
  }

  async function settlePreview(item, destination) {
    const startX = item.clientX - item.offsetX;
    const startY = item.clientY - item.offsetY;
    const target = item.slots[destination];
    await animate(item, (fraction) => {
      const canvas = svg.getBoundingClientRect();
      drawPreview(
        item,
        interpolate(startX, canvas.left + target.left, fraction),
        interpolate(startY, canvas.top + target.center - item.height / 2, fraction),
        item.to !== null,
      );
    });
    const offset = target.y - item.slots[item.from].y;
    drawLeaf(item, item.from, offset);
    Object.assign(item.movements[item.from], { offset, target: offset });
    item.leaves[item.from].classList.remove('leaf-dragging');
    svg.classList.remove('reordering');
    preview.hidden = true;
  }

  async function finish(event, drop = false) {
    if (!drag || (event && event.pointerId !== drag.pointerId)) return;
    if (drop && drag.active && drag.leaves[drag.from].isConnected) {
      drag.clientX = event.clientX;
      drag.clientY = event.clientY;
      updateTarget();
    } else {
      drop = false;
    }
    const item = drag;
    drag = null;
    cancelAnimationFrame(frame);
    if (!item.active) return;
    settling = true;
    suppressClick = true;
    if (svg.hasPointerCapture(item.pointerId)) svg.releasePointerCapture(item.pointerId);
    const commits = drop && item.to !== null && item.to !== item.from && canReorder();
    onTarget(null);
    if (!commits) shiftNeighbors(item, null);
    const settled = settlePreview(item, commits ? item.to : item.from);
    try {
      const applied = commits ? await onReorder(item.id, item.to, settled) : false;
      await settled;
      if (commits && !applied && item.leaves[item.from].isConnected) {
        shiftNeighbors(item, null);
        moveToward(item, item.from, item.from, performance.now());
        await animate(item, () => {});
      }
    } finally {
      settling = false;
    }
  }

  svg.addEventListener('pointerdown', (event) => {
    if (settling) return;
    suppressClick = false;
    if (drag || !event.isPrimary || event.button !== 0 || !canReorder()) return;
    const leaf = event.target.closest('[data-leaf-id]');
    if (!leaf) return;
    const leaves = [...svg.querySelectorAll('[data-leaf-id]')];
    const canvas = svg.getBoundingClientRect();
    const slots = leaves.map((item) => {
      const box = item.querySelector('.node-box');
      const bounds = box.getBoundingClientRect();
      return {
        x: Number(box.getAttribute('x')),
        y: Number(box.getAttribute('y')),
        center: bounds.top + bounds.height / 2 - canvas.top,
        left: bounds.left - canvas.left,
      };
    });
    const links = new Map();
    for (const edge of svg.querySelectorAll('[data-leaf-edge]')) {
      const { leafEdge: id, prefix, x1, y1, x2, y2, slope } = edge.dataset;
      const current = links.get(id) || [];
      current.push({ edge, prefix, start: { x: Number(x1), y: Number(y1), slope: Number(slope) }, x: Number(x2), y: Number(y2) });
      links.set(id, current);
    }
    const rect = leaf.querySelector('.node-box').getBoundingClientRect();
    drag = {
      id: leaf.dataset.leafId, pointerId: event.pointerId, leaves, slots, links, from: leaves.indexOf(leaf),
      startX: event.clientX, startY: event.clientY,
      offsetX: event.clientX - rect.left, offsetY: event.clientY - rect.top,
      width: rect.width, height: rect.height, to: null, active: false,
      movements: leaves.map(() => ({ offset: 0, start: 0, target: 0, started: 0 })),
    };
  });

  window.addEventListener('pointermove', (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const { clientX, clientY } = event;
    if (!drag.active) {
      if (Math.hypot(clientX - drag.startX, clientY - drag.startY) < 5) return;
      drag.active = true;
      const leaf = drag.leaves[drag.from];
      leaf.classList.add('leaf-dragging');
      svg.classList.add('reordering');
      svg.setPointerCapture(event.pointerId);
      preview.querySelector('.drag-preview-label').textContent = leaf.dataset.leafLabel;
      preview.style.width = drag.width + 'px';
      preview.style.height = drag.height + 'px';
      preview.style.fontSize = Math.max(10, 13 * drag.width / 154) + 'px';
      preview.dataset.valid = 'false';
      preview.hidden = false;
      onStart();
      frame = requestAnimationFrame(nextFrame);
    }
    drag.clientX = clientX;
    drag.clientY = clientY;
    updateTarget();
    drawPreview(drag, clientX - drag.offsetX, clientY - drag.offsetY, drag.to !== null);
  });
  window.addEventListener('pointerup', (event) => void finish(event, true));
  window.addEventListener('pointercancel', (event) => void finish(event));
  window.addEventListener('blur', () => void finish());
  window.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && drag) void finish();
  });
  svg.addEventListener('lostpointercapture', (event) => void finish(event));
  viewport.addEventListener('click', (event) => {
    if (suppressClick && event.detail) {
      suppressClick = false;
      event.stopPropagation();
    }
  }, true);

  svg.addEventListener('keydown', (event) => {
    const leaf = event.target.closest('[data-leaf-id]');
    if (!leaf || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return;
    event.preventDefault();
    if (settling || !canReorder()) return;
    const id = leaf.dataset.leafId;
    onReorder(id, getOrder().indexOf(id) + (event.key === 'ArrowUp' ? -1 : 1));
  });
}

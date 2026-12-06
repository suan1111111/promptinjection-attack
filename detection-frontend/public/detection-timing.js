function estimatedStarts(plan) {
  const starts = new Map();
  let time = 0;
  for (const step of [...plan.pattern_steps, plan.completion]) {
    for (const operation of step?.newly_scheduled || []) {
      starts.set(operation.operation_id, time);
      time += operation.estimated_cost_ms;
    }
    time += step?.rule_eval_ms || 0;
  }
  return starts;
}

export function comparePlanTimings(previous, current) {
  const previousSteps = new Map(previous?.pattern_steps.map((step) => [step.pattern_id, step]));
  const steps = new Map();
  for (const step of current.pattern_steps) {
    const before = previousSteps.get(step.pattern_id) ?? null;
    const cumulativeDelta = before ? step.cumulative_cost_ms - before.cumulative_cost_ms : null;
    const stepDelta = before ? step.marginal_estimated_cost_ms - before.marginal_estimated_cost_ms : null;
    steps.set(step.pattern_id, { before, after: step, cumulativeDelta, stepDelta });
  }

  const previousStarts = previous ? estimatedStarts(previous) : new Map();
  const currentStarts = estimatedStarts(current);
  const operations = new Map();
  for (const [operation, after] of Object.entries(current.operation_schedule)) {
    const before = previous?.operation_schedule[operation] ?? null;
    const beforeMs = previousStarts.get(operation) ?? null;
    const afterMs = currentStarts.get(operation);
    if (!Number.isFinite(afterMs)) continue;
    const delta = Number.isFinite(beforeMs) ? afterMs - beforeMs : null;
    operations.set(operation, { before, after, beforeMs, afterMs, delta });
  }
  return { steps, operations, hasPreviousOrder: previous !== null };
}

export function summarizeNodeTimings(runs, nodes) {
  const leaves = new Map(nodes.filter((node) => node.role === 'leaf').map((node) => [node.patternId, node.id]));
  const computeNodes = new Map(nodes.flatMap((node) => (node.ops || []).map((op) => [op, node.id])));
  const totals = new Map();

  for (const run of runs) {
    const sampleTimes = new Map();
    for (const trace of run.pattern_traces || []) {
      const id = leaves.get(trace.pattern_id);
      if (id && trace.status !== 'skipped' && Number.isFinite(trace.elapsed_ms)) {
        sampleTimes.set(id, trace.elapsed_ms);
      }
    }
    for (const trace of run.operation_traces || []) {
      const id = computeNodes.get(trace.operation_id);
      if (id && trace.status === 'completed' && !trace.reused && Number.isFinite(trace.elapsed_ms)) {
        sampleTimes.set(id, (sampleTimes.get(id) ?? 0) + trace.elapsed_ms);
      }
    }
    for (const [id, ms] of sampleTimes) {
      const total = totals.get(id) ?? { ms: 0, samples: 0 };
      total.ms += ms;
      total.samples += 1;
      totals.set(id, total);
    }
  }

  return Object.fromEntries([...totals].map(([id, { ms, samples }]) => [id, { meanMs: ms / samples, samples }]));
}

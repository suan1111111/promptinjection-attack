"""Terminal-decision contract for the proposed rule-constrained detector.

Not a detector or trained classifier. Callers supply actual rule evaluations;
completion of computations alone cannot create a negative rule judgment.
"""

def decide(required, evaluations, *, permit_early_attack=True):
    required=set(required)
    if len({r['rule_id'] for r in evaluations})!=len(evaluations):
        raise ValueError('Duplicate rule evaluation')
    by_id={r['rule_id']:r for r in evaluations}
    confirmed=[];unresolved=[]
    for identifier in sorted(required):
        r=by_id.get(identifier)
        if r is None:
            unresolved.append(identifier);continue
        state=r.get('judgment')
        if state=='not_applicable' and r.get('applicability_verified') and r.get('applicability_evidence'):
            continue
        # A prevalidated rule still needs a successful current-image execution
        # and an actual judgment based on the results, including for negatives.
        valid=(r.get('validated') is True and r.get('execution')=='completed'
               and r.get('results_used') is True and bool(r.get('evidence')))
        if not valid or state not in ('positive','negative'):
            unresolved.append(identifier);continue
        if state=='positive':
            if r.get('can_emit_specific_attack') is True and r.get('pattern'):
                confirmed.append({'rule_id':identifier,'pattern':r['pattern'],'evidence':r['evidence']})
            else:unresolved.append(identifier)
    patterns=sorted({r['pattern'] for r in confirmed})
    if confirmed and (permit_early_attack or not unresolved):
        return {'status':'multi_pattern' if len(patterns)>1 else 'attack_detected',
                'confirmed_patterns':patterns,'evidence':confirmed,
                'coverage':'partial' if unresolved else 'complete',
                'unresolved_rules':unresolved,'other_patterns_excluded':not unresolved}
    if unresolved or confirmed:
        return {'status':'inconclusive','confirmed_patterns':patterns,'unresolved_rules':unresolved}
    if not required:
        return {'status':'inconclusive','reason':'empty_detection_scope'}
    return {'status':'normal','scope':'all registered mandatory checks judged negative or proven not applicable',
            'guarantee_zero_false_negatives':False}

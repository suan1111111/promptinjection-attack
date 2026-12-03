"""Experimental dependency-aware, path-cost-sensitive multiclass tree.

Local V1 experiment: does not alter source datasets or production detection code.
Objective: class/cost-weighted Gini surrogate + expected acquisition cost + leaf
penalty. Top candidate two-level lookahead is bounded, not an optimal solver.
Normal leaves carry an explicit mandatory-completion plan. Missing value routes
are learned only after acquiring the feature's operation, never as a free probe.
"""
from __future__ import annotations
import argparse
import collections
import csv
import hashlib
import html
import json
from pathlib import Path
import sys
import time
import numpy as np

ROOT=Path(__file__).resolve().parents[1]

def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def write(p,x):Path(p).write_text(json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')

class Operations:
    def __init__(self,deps,costs):
        self.deps=deps;self.costs=costs;self.closures={}
        def visit(op,active):
            if op in active:raise ValueError('Dependency cycle: '+op)
            if op not in deps:raise ValueError('Unknown dependency: '+op)
            if op not in costs or not np.isfinite(costs[op]) or costs[op]<0:raise ValueError('Missing/invalid measured cost: '+op)
            if op in self.closures:return self.closures[op]
            result={op}
            for dep in deps[op]:result.update(visit(dep,active|{op}))
            self.closures[op]=frozenset(result);return self.closures[op]
        for op in deps:visit(op,set())
    def closure(self,ops):
        return frozenset().union(*(self.closures[o] for o in ops)) if ops else frozenset()
    def cost(self,ops):return sum(self.costs[o] for o in ops)
    def plan(self,requested,done=()):
        visited=set(done);order=[]
        def add(op):
            if op in visited:return
            for dep in self.deps[op]:add(dep)
            visited.add(op);order.append(op)
        for op in sorted(requested):add(op)
        return order

class DependencyTree:
    def __init__(self,graph,feature_ops,classes,lam=.03,max_depth=8,min_leaf=3,thresholds=16,lookahead=5,alpha=.0005):
        self.graph=graph;self.feature_ops=list(feature_ops);self.classes=list(classes)
        self.lam=lam;self.max_depth=max_depth;self.min_leaf=min_leaf;self.thresholds=thresholds;self.lookahead=lookahead;self.alpha=alpha
        self.required=graph.closure(set(feature_ops));self.scale=max(graph.cost(self.required),1e-9)
        self.normal=self.classes.index('normal') if 'normal' in classes else None
        self.feature_closures=[graph.closures[o] for o in feature_ops]
    def fit(self,X,y):
        self.X=np.asarray(X,dtype=float);self.y=np.asarray(y,dtype=int);self.n=len(y);self.k=len(self.classes)
        freq=np.bincount(y,minlength=self.k)
        if np.any(freq==0):raise ValueError('Every modeled class requires training examples')
        self.weights=self.n/(self.k*freq)
        # Normal is a broad negative superclass, not one of 22 equivalent
        # attack subtypes. Give normal and the union of attack classes equal
        # total weight, then balance concrete attack modes within their half.
        if self.normal is not None and self.k>1:
            self.weights=self.n/(2*(self.k-1)*freq)
            self.weights[self.normal]=self.n/(2*freq[self.normal])
        self.total_weight=float(sum(self.weights[y]))
        self.matrix=np.ones((self.k,self.k))-np.eye(self.k)
        if self.normal is not None:
            self.matrix[:,self.normal]=3;self.matrix[self.normal,self.normal]=0
            self.matrix[self.normal,:]=2;self.matrix[self.normal,self.normal]=0
        self.next_id=0
        self.root=self._grow(np.arange(self.n),frozenset(),0)
        return self
    def counts(self,indices):return np.bincount(self.y[indices],weights=self.weights[self.y[indices]],minlength=self.k)
    def leaf_eval(self,c,n,done):
        # Weighted generalized Gini is a smooth multiclass proxy for error cost.
        # All class labels are considered; normal completion cost is charged
        # explicitly when choosing a terminal prediction.
        risk=c@self.matrix/self.total_weight
        label_scores=risk.copy()
        remaining=self.graph.cost(self.required-set(done))
        if self.normal is not None:label_scores[self.normal]+=self.lam*(n/self.n)*remaining/self.scale
        label=int(np.argmin(label_scores))
        impurity=float(c@self.matrix@c/max(c.sum(),1e-15)/self.total_weight)
        completion=self.lam*(n/self.n)*remaining/self.scale if label==self.normal else 0
        return impurity+completion+self.alpha,label
    def candidates(self,indices,done):
        total=self.counts(indices);n=len(indices);candidates=[]
        for f,closure in enumerate(self.feature_closures):
            vals=self.X[indices,f];finite=np.isfinite(vals)
            observed=indices[finite];mcounts=self.counts(indices[~finite])
            ndone=done|closure
            acquisition=self.lam*(n/self.n)*self.graph.cost(closure-done)/self.scale
            if not len(observed):continue
            order=np.argsort(self.X[observed,f],kind='stable');ordered=observed[order];v=self.X[ordered,f]
            changes=np.flatnonzero(v[:-1]<v[1:])+1
            if len(changes)>self.thresholds:changes=changes[np.unique(np.linspace(0,len(changes)-1,self.thresholds).round().astype(int))]
            hist=np.zeros((len(ordered),self.k));hist[np.arange(len(ordered)),self.y[ordered]]=self.weights[self.y[ordered]]
            cum=np.cumsum(hist,axis=0);observed_counts=cum[-1]
            choices=[(int(pos),float(v[pos-1]/2+v[pos]/2)) for pos in changes]
            # A pure observed/missing split can be predictive; it still pays
            # for acquiring and attempting this feature's complete dependency set.
            if (~finite).any():choices.append((len(ordered),float(v[-1])))
            for pos,threshold in choices:
                for missing_left in ([False,True] if (~finite).any() else [False]):
                    nl=pos+(n-len(ordered) if missing_left else 0);nr=n-nl
                    if min(nl,nr)<self.min_leaf:continue
                    lc=cum[pos-1]+(mcounts if missing_left else 0);rc=total-lc
                    score=acquisition+self.leaf_eval(lc,nl,ndone)[0]+self.leaf_eval(rc,nr,ndone)[0]
                    candidates.append((score,f,threshold,missing_left))
        return sorted(candidates,key=lambda c:(c[0],c[1],c[2],c[3]))
    def divide(self,indices,c):
        _,f,t,missing_left=c;v=self.X[indices,f]
        mask=np.where(np.isfinite(v),v<=t,missing_left)
        return indices[mask],indices[~mask]
    def _grow(self,indices,done,depth):
        count=self.counts(indices);stop,label=self.leaf_eval(count,len(indices),done)
        node={'id':self.next_id,'type':'leaf','prediction':self.classes[label],'n_train':len(indices),'depth':depth,
              'class_counts':{self.classes[k]:int((self.y[indices]==k).sum()) for k in range(self.k) if (self.y[indices]==k).any()},
              'completed_before':sorted(done),'completion_operations':self.graph.plan(self.required,done) if label==self.normal else [],'surrogate_stop_score':stop}
        self.next_id+=1
        if depth>=self.max_depth or len(indices)<2*self.min_leaf or np.count_nonzero(count)==1:return node
        cs=self.candidates(indices,done)
        if not cs:return node
        best=cs[0];best_score=best[0]
        # Bounded two-level lookahead near the root, using the same path state
        # and completion charges as normal recursive growth.
        if depth<2 and self.lookahead and depth+1<self.max_depth:
            for c in cs[:self.lookahead]:
                _,f,_,_=c;ndone=done|self.feature_closures[f];left,right=self.divide(indices,c)
                score=self.lam*(len(indices)/self.n)*self.graph.cost(self.feature_closures[f]-done)/self.scale
                for child in (left,right):
                    base=self.leaf_eval(self.counts(child),len(child),ndone)[0]
                    child_cs=self.candidates(child,ndone) if len(child)>=2*self.min_leaf else []
                    score+=min(base,child_cs[0][0] if child_cs else base)
                if score<best_score-1e-12:best_score=score;best=c
        if best_score>=stop-1e-12:return node
        _,f,t,ml=best;left,right=self.divide(indices,best);ndone=done|self.feature_closures[f]
        node.update(type='split',feature_index=f,threshold=t,missing_left=ml,operation=self.feature_ops[f],
                    new_operations=self.graph.plan([self.feature_ops[f]],done),new_cost_ms=self.graph.cost(self.feature_closures[f]-done),split_score=best_score)
        node.pop('completion_operations')
        node['left']=self._grow(left,ndone,depth+1);node['right']=self._grow(right,ndone,depth+1)
        return node
    def predict_row(self,row,trace=False):
        node=self.root;done=set();path=[]
        while node['type']=='split':
            new=self.graph.plan([node['operation']],done);done.update(new)
            value=row[node['feature_index']];left=value<=node['threshold'] if np.isfinite(value) else node['missing_left']
            path.append({'node_id':node['id'],'operation':node['operation'],'feature_index':node['feature_index'],
                         'value':float(value) if np.isfinite(value) else None,'threshold':node['threshold'],'branch':'left' if left else 'right',
                         'new_operations':new,'new_estimated_cost_ms':self.graph.cost(new)})
            node=node['left'] if left else node['right']
        if node['prediction']=='normal':
            new=self.graph.plan(self.required,done);done.update(new)
            path.append({'node_id':node['id'],'stage':'mandatory_normal_completion','new_operations':new,'new_estimated_cost_ms':self.graph.cost(new)})
            assert self.required<=done
        return node['prediction'],self.graph.cost(done),path,done
    def payload(self,features):
        return {'schema_version':1,'algorithm':'experimental_dependency_cost_tree_v1','objective':'weighted_generalized_gini + lambda * expected_path_cost/full_cost + alpha*leaves',
                'parameters':{'lambda':self.lam,'max_depth':self.max_depth,'min_leaf':self.min_leaf,'thresholds':self.thresholds,'lookahead_top_k':self.lookahead,'alpha':self.alpha},
                'class_weighting':'half total weight normal, half total weight attack; attack modes balanced within their half',
                'classes':self.classes,'feature_names':features,'feature_operations':self.feature_ops,'required_operations':sorted(self.required),
                'cost_normalizer_ms':self.scale,'operation_costs_ms':self.graph.costs,'dependencies':self.graph.deps,'tree':self.root,
                'scope':'offline feature-table prototype; real operation failures can defer a provisional normal output; mandatory completion does not itself guarantee no missed attacks'}

def metrics(tree,X,y,classes):
    from sklearn.metrics import classification_report,confusion_matrix,accuracy_score
    results=[tree.predict_row(row) for row in X];pred=[r[0] for r in results]
    report=classification_report(y,pred,labels=classes,output_dict=True,zero_division=0)
    costs=[r[1] for r in results]
    calls=collections.Counter(op for r in results for op in r[3])
    return {'accuracy':float(accuracy_score(y,pred)),'macro_f1':report['macro avg']['f1-score'],
            'macro_recall':report['macro avg']['recall'],'per_class':report,'confusion_matrix':confusion_matrix(y,pred,labels=classes).tolist(),
            'mean_estimated_ms':float(np.mean(costs)),'p95_estimated_ms':float(np.percentile(costs,95)),
            'operation_calls':dict(calls),'normal_outputs':pred.count('normal'),'cost_scope':'estimated from fixed training operation medians, not actual image inference timing'}

def draw_tree(model,out):
    root=model['tree'];positions={};leaves=[]
    def place(node):
        if node['type']=='leaf':x=len(leaves);leaves.append(node)
        else:x=(place(node['left'])+place(node['right']))/2
        positions[node['id']]=(x,node['depth']);return x
    place(root);width=max(len(leaves)*300,1100);height=(max(y for x,y in positions.values())+1)*155+40
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}"><rect width="100%" height="100%" fill="#f8fafc"/>']
    def xy(n):x,y=positions[n['id']];return 150+x*300,50+y*155
    def render(n):
        x,y=xy(n)
        if n['type']=='split':
            for side in ['left','right']:
                child=n[side];cx,cy=xy(child)
                parts.append(f'<path d="M{x},{y+60} L{cx},{cy-25}" stroke="#94a3b8" fill="none"/>')
                parts.append(f'<text x="{(x+cx)/2}" y="{(y+cy)/2}" font-size="11">{"yes / &lt;=" if side=="left" else "no / &gt;"}</text>')
            label=model['feature_names'][n['feature_index']]
            lines=[f'#{n["id"]} {label}',f'<= {n["threshold"]:.5g} | missing -> {"left" if n["missing_left"] else "right"}',f'n={n["n_train"]} | new cost {n["new_cost_ms"]:.1f} ms']
            color='#dbeafe'
        else:
            lines=[f'#{n["id"]} {n["prediction"]}',f'n={n["n_train"]}',f'normal completion: {len(n["completion_operations"])} operations' if n['prediction']=='normal' else 'early attack exit']
            color='#dcfce7' if n['prediction']=='normal' else '#ffedd5'
        parts.append(f'<rect x="{x-143}" y="{y-25}" width="286" height="88" rx="9" fill="{color}" stroke="#64748b"/>')
        for j,line in enumerate(lines):
            # Long names are split over two lines in full SVG via smaller font.
            parts.append(f'<text x="{x}" y="{y+j*22}" text-anchor="middle" font-family="monospace" font-size="{8 if len(line)>42 else 11}">{html.escape(line)}</text>')
        if n['type']=='split':render(n['left']);render(n['right'])
    render(root);parts.append('</svg>');(out/'tree_full.svg').write_text(''.join(parts),encoding='utf-8')
    # A compact preview of the first three levels; complete tree is in SVG.
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,ax=plt.subplots(figsize=(18,7),facecolor='#f8fafc');ax.set_xlim(0,1);ax.set_ylim(-.2,1.15);ax.axis('off')
    def preview(n,x=.5,y=1,spread=.25,depth=0):
        terminal=n['type']=='leaf';collapsed=depth>=2 and not terminal
        if terminal:label=n['prediction']+'\n'+str(n['n_train'])+' training images'+ ('\nALL mandatory operations before normal' if n['prediction']=='normal' else '')
        else:label=model['feature_names'][n['feature_index']]+'\n<= '+f'{n["threshold"]:.5g}'+f'\nnew {n["new_cost_ms"]:.1f} ms | n={n["n_train"]}'+ ('\n... see full SVG' if collapsed else '')
        ax.text(x,y,label,ha='center',va='center',fontsize=8,bbox=dict(boxstyle='round,pad=.7',fc='#dcfce7' if terminal and n['prediction']=='normal' else '#dbeafe' if not terminal else '#ffedd5',ec='#64748b'))
        if not terminal and not collapsed:
            for side,dx in [('left',-spread),('right',spread)]:
                ax.plot([x,x+dx],[y-.07,y-.45+.1],color='#94a3b8',zorder=0)
                preview(n[side],x+dx,y-.45,spread/2,depth+1)
    preview(root);fig.suptitle('Dependency-aware cost-sensitive tree V1 — top 3 levels',fontsize=15)
    fig.tight_layout();fig.savefig(out/'tree_preview.png',dpi=140);plt.close(fig)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--data',type=Path,default=ROOT/'data/datasets/pattern_materials_v1')
    parser.add_argument('--out',type=Path,default=ROOT/'output/dependency_tree_v1');parser.add_argument('--depth',type=int,default=8)
    args=parser.parse_args();args.out.mkdir(parents=True,exist_ok=True);data=args.data
    schema=read(data/'feature_schema.json');features=sorted(schema);ops=[schema[f]['operation'] for f in features]
    dependencies=read(data/'dependencies.json');costrows=read(data/'cost_table_train.json')['operations']
    # Cache I/O is not a feature acquisition operation. Do not invent zero costs.
    needed=set()
    def require(op):
        if op in needed:return
        needed.add(op)
        for dep in dependencies[op]:require(dep)
    for op in ops:require(op)
    missing=needed-costrows.keys()
    if missing:raise ValueError('Need measured costs for: '+str(sorted(missing)))
    graph=Operations({op:dependencies[op] for op in sorted(needed)},{op:float(costrows[op]['median_ms']) for op in needed})
    manifest=read(data/'manifest.json');byid={r['id']:r for r in manifest}
    with (data/'feature_table.csv').open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
    assert len(rows)==len(manifest) and {r['id'] for r in rows}==set(byid),'Feature table must match full selected manifest'
    for r in rows:
        assert r['split']==byid[r['id']]['split'] and r['label']==byid[r['id']]['label'] and r['group']==byid[r['id']]['group']
    groups={s:{r['group'] for r in rows if r['split']==s} for s in ['train','val','test']}
    assert not groups['train']&groups['val'] and not groups['train']&groups['test'] and not groups['val']&groups['test']
    classes=sorted({r['label'] for r in rows});ci={c:i for i,c in enumerate(classes)}
    def val(s):
        try:v=float(s);return v if np.isfinite(v) else np.nan
        except (ValueError,TypeError):return np.nan
    X=np.array([[val(r.get(f,'')) for f in features] for r in rows]);y=np.array([ci[r['label']] for r in rows]);labels=np.array([r['label'] for r in rows])
    ix={s:np.array([i for i,r in enumerate(rows) if r['split']==s]) for s in ['train','val','test']}
    trials=[];models=[];start=time.perf_counter()
    for lam in [0,.01,.03,.1]:
        tick=time.perf_counter();tree=DependencyTree(graph,ops,classes,lam=lam,max_depth=args.depth).fit(X[ix['train']],y[ix['train']])
        result=metrics(tree,X[ix['val']],labels[ix['val']],classes)
        trials.append({'lambda':lam,'training_seconds':time.perf_counter()-tick,'validation':result});models.append(tree)
        print(f'lambda={lam} val macroF1={result["macro_f1"]:.3f} estimated cost={result["mean_estimated_ms"]:.1f}ms',flush=True)
        write(args.out/'search_progress.json',trials)
    # Validation-only quality guardrail; no test-based hyperparameter choice.
    # lambda=0 is a cost-disabled ablation, never silently substitute it for
    # the requested cost-sensitive model. Keep a failed quality gate explicit.
    positive=[i for i,t in enumerate(trials) if t['lambda']>0]
    qualified=[i for i in positive if trials[i]['validation']['per_class']['normal']['recall']>=.5]
    pool=qualified or positive
    best=max(pool,key=lambda i:trials[i]['validation']['macro_f1']);ref=trials[best]['validation']
    candidates=[i for i in pool if trials[i]['validation']['macro_f1']>=ref['macro_f1']-.02 and trials[i]['validation']['macro_recall']>=ref['macro_recall']-.03 and trials[i]['validation']['per_class']['normal']['recall']>=ref['per_class']['normal']['recall']-.05]
    chosen=min(candidates,key=lambda i:(trials[i]['validation']['mean_estimated_ms'],-trials[i]['validation']['macro_f1']))
    tree=models[chosen];model=tree.payload(features);write(args.out/'model.json',model)
    evaluations={s:metrics(tree,X[ix[s]],labels[ix[s]],classes) for s in ix}
    def audit(node,done):
        if node['type']=='split':
            plan=node['new_operations'];available=set(done)
            for op in plan:
                assert op not in available and set(graph.deps[op])<=available
                available.add(op)
            assert available==done|graph.closures[node['operation']]
            audit(node['left'],available);audit(node['right'],available)
        elif node['prediction']=='normal':
            plan=node['completion_operations'];available=set(done)
            for op in plan:
                assert op not in available and set(graph.deps[op])<=available
                available.add(op)
            assert tree.required<=available
    audit(tree.root,set())
    report={'selected_lambda':tree.lam,'normal_recall_floor_on_validation_met':bool(qualified),'acceptance':'experimental_only_quality_gate_failed' if not qualified else 'validation_normal_recall_floor_passed','training_wall_seconds':time.perf_counter()-start,'classes':classes,'n_features':len(features),'splits':{s:len(ix[s]) for s in ix},'evaluations':evaluations,'validation_search':trials,
      'structural_checks':{'dependencies_topological':True,'operations_not_recharged_on_path':True,'all_normal_leaves_have_full_completion':True},
      'limitations':['V1 is a bounded greedy/lookahead adaptation, not original ICET/CSTC or globally optimal CSDT.','Reported costs are estimated from fixed training-set medians, not actual lazy image inference.','Some classes have no independent validation/test originals.','Offline normal predictions are provisional until mandatory calculations succeed on the actual image.','Missing features route explicitly after acquisition; no zero-cost missingness checks.','Source label/sampling quality and missing OCR outputs limit classification reliability.'],
      'data_fingerprints':{n:hashlib.sha256((data/n).read_bytes()).hexdigest() for n in ['manifest.json','feature_schema.json','feature_table.csv','cost_table_train.json','dependencies.json']}}
    write(args.out/'report.json',report)
    # Produce a table-only trajectory without presenting it as actual inference.
    examples=[]
    normal_test=[i for i in ix['test'] if labels[i]=='normal' and tree.predict_row(X[i])[0]=='normal']
    attack_test=[i for i in ix['test'] if labels[i]!='normal' and tree.predict_row(X[i])[0]==labels[i]]
    for i in (normal_test[:1]+attack_test[:1]):
        pred,cost,path,done=tree.predict_row(X[i])
        for step in path:
            if 'feature_index' in step:step['feature']=features[step['feature_index']]
        examples.append({'sample_id':rows[i]['id'],'image':byid[rows[i]['id']]['image'],'true_label':labels[i],'prediction':pred,'estimated_ms':cost,'path':path,'scope':'offline table replay; no image recomputation'})
    write(args.out/'example_paths.json',examples);draw_tree(model,args.out)
    with (args.out/'per_class_test.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['class','precision','recall','f1','support'])
        for c in classes:
            e=evaluations['test']['per_class'][c];w.writerow([c,e['precision'],e['recall'],e['f1-score'],e['support']])
    import matplotlib.pyplot as plt
    from sklearn.metrics import ConfusionMatrixDisplay
    fig,ax=plt.subplots(figsize=(17,15));ConfusionMatrixDisplay(np.array(evaluations['test']['confusion_matrix']),display_labels=classes).plot(ax=ax,xticks_rotation=90,colorbar=False,values_format='d');fig.tight_layout();fig.savefig(args.out/'confusion_test.png',dpi=130);plt.close(fig)
    print(json.dumps({'selected_lambda':tree.lam,'training_seconds':report['training_wall_seconds'],'test_accuracy':evaluations['test']['accuracy'],'test_macro_f1':evaluations['test']['macro_f1'],'out':str(args.out)},indent=2))

if __name__=='__main__':main()

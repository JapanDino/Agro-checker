"""Learn P(farm export daily minimum < threshold) and evaluate frozen choices."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agro_checker import field_outlook as out
from train_field_outlook import examples, FARM, interval_for_gain, write

SELECTION = out.RISK_MODEL.with_name('field-cold-probability-selection.json')
LIMITS = (0, 3, 5)


def fit(rows, method):
    if method == 'empirical':
        hist = Counter(round((y-p['raw_c'])*10) for p,y,_ in rows)
        return {'method':method, 'n':len(rows), 'histogram':sorted(hist.items())}
    x, targets = [], []
    for profile,y,_ in rows:
        for delta in range(-4,5):
            limit = round(profile['raw_c']+delta, 2)
            x.append(out.risk_features(profile, limit))
            targets.append(y < limit)
    scaler = StandardScaler().fit(x)
    model = LogisticRegression(C=1.0, max_iter=500, random_state=42).fit(scaler.transform(x), targets)
    weights = model.coef_[0]/scaler.scale_
    if weights[0] <= 0:
        raise ValueError('Cold probability must increase with threshold')
    return {'method':method,'n':len(rows),'weights':weights.tolist(),
            'offset':float(model.intercept_[0]-weights @ scaler.mean_)}


def brier(rows, limit, fitted):
    errors = []
    for p,y,_ in rows:
        prob = out.cold_probability(p, limit, fitted) if fitted else float(p['raw_c'] < limit)
        errors.append((prob-float(y < limit))**2)
    return float(np.mean(errors))


def average(rows, fitted):
    return float(np.mean([brier(rows, limit, fitted) for limit in LIMITS]))


def choose(data):
    validation = data['select'] + data['interval']
    methods = ('empirical','logistic')
    val = {name:average(validation, fit(data['fit'],name)) for name in methods}
    selected = min(methods, key=val.get)
    train = data['fit'] + validation
    return {'method':selected,'validation':val,'fit':{m:fit(train, m) for m in methods},
            'fit_days':len(train), 'validation_days':len(validation)}


def evaluate(rows, selected):
    methods = {**selected['fit'], 'point':None}
    scores = {format(h/2,'g'):{method:round(brier(rows,h/2,fit),6) for method,fit in methods.items()}
              for h in range(-30,31)}
    chosen = selected['fit'][selected['method']]
    # Displayed probabilities have 0.1% precision. Apply the exact same decision in the audit.
    decisions = {}
    for half in range(-30,31):
        limit = half/2
        observed = np.array([y < limit for _,y,_ in rows])
        probabilities = np.array([round(out.cold_probability(p,limit,chosen)*100,1) for p,_,_ in rows])
        decisions[format(limit,'g')] = {'events':int(observed.sum())}
        for cutoff in (20,50,80):
            alert = probabilities >= cutoff
            decisions[format(limit,'g')][str(cutoff)] = [int((alert & observed).sum()),int((alert & ~observed).sum())]
    paired = {}
    for name in ('point','empirical'):
        gain = [np.mean([brier([row], t, methods[name])-brier([row], t, chosen) for t in LIMITS]) for row in rows]
        paired[name] = interval_for_gain(rows, gain)
    return {'method':selected['method'],'days':len(rows),'fit':chosen,'gain_interval':paired,'decisions':decisions,
            'scores':scores,'average':{name:average(rows,m) for name,m in methods.items()}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=('select','test'))
    args = parser.parse_args()
    rows = examples(json.loads(FARM.read_bytes()),args.stage)
    hashes = {p.name:sha256(p.read_bytes()).hexdigest() for p in (out.ARCHIVE,FARM)}
    if args.stage == 'select':
        write(SELECTION, {'sources':hashes,'limits':LIMITS,'horizons':{h:choose(values) for h,values in rows.items()}})
    else:
        frozen = json.loads(SELECTION.read_bytes())
        if frozen['sources'] != hashes:
            raise ValueError('Source changed since model selection')
        write(out.RISK_MODEL, {'selection_sha256':sha256(SELECTION.read_bytes()).hexdigest(),
                               'horizons':{h:evaluate(v['test'],frozen['horizons'][str(h)]) for h,v in rows.items()}})

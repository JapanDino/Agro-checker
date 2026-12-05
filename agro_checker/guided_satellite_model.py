"""Portable inference for the frozen prospective Sentinel logistic regression."""
from functools import lru_cache
import json
from math import exp, fsum, isfinite

from .pipeline import ROOT

_PORTABLE = ROOT / 'data/prospective-scouting/frozen/logit-portable.json'


@lru_cache(maxsize=1)
def _parameters():
    with _PORTABLE.open(encoding='utf-8') as source:
        artifact = json.load(source)
    features = artifact['features']
    mean, scale, weights = artifact['mean'], artifact['scale'], artifact['coefficients']
    intercept = artifact['intercept']
    if (len(features) != 30 or not len(mean) == len(scale) == len(weights) == len(features)
            or not all(isfinite(value) for value in [*mean, *scale, *weights, intercept])
            or any(value <= 0 for value in scale)):
        raise ValueError('Invalid guided satellite model parameters')
    return tuple(zip(mean, scale, weights)), intercept


def model_score(features):
    """Return the archived satellite event classifier score for the frozen feature order."""
    parameters, intercept = _parameters()
    if len(features) != len(parameters) or not all(isfinite(value) for value in features):
        raise ValueError('Invalid guided satellite model features')
    margin = intercept + fsum((value - mean) / scale * weight
                              for value, (mean, scale, weight) in zip(features, parameters))
    tail = exp(-abs(margin))
    return 1 / (1 + tail) if margin >= 0 else tail / (1 + tail)

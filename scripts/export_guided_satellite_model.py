"""Export the registered logistic model using requirements-prospective-lock.txt."""
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import joblib

from agro_checker.scouting_review import checked


def main():
    frozen = ROOT / 'data/prospective-scouting/frozen'
    protocol = checked(frozen / 'protocol.json')['payload']
    packages = {'joblib': 'joblib', 'numpy': 'numpy', 'sklearn': 'scikit-learn'}
    if any(version(package) != protocol['environment'][key] for key, package in packages.items()):
        raise ValueError('Install the registered versions in requirements-prospective-lock.txt')
    registered = protocol['models']['logit']
    model_path = frozen / 'logit.joblib'
    if (registered['file'] != model_path.name
            or hashlib.sha256(model_path.read_bytes()).hexdigest() != registered['sha256']):
        raise ValueError('Frozen logistic model failed registration check')
    model = joblib.load(model_path)
    logistic = model['model']
    if model['method'] != 'logit' or logistic.classes_.tolist() != [False, True]:
        raise ValueError('Unexpected classifier or class order')
    portable = dict(sourceSha256=registered['sha256'], features=protocol['features'],
                    mean=model['mean'].tolist(), scale=model['scale'].tolist(),
                    coefficients=logistic.coef_[0].tolist(), intercept=float(logistic.intercept_[0]))
    (frozen / 'logit-portable.json').write_text(
        json.dumps(portable, indent=2, allow_nan=False) + '\n', encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main()

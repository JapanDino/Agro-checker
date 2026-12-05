import hashlib
import json
import unittest

from agro_checker.guided_satellite_model import model_score
from agro_checker.scouting_review import STUDY, checked


class GuidedSatelliteModelTest(unittest.TestCase):
    def test_portable_model_matches_frozen_source_and_all_published_scores(self):
        frozen = STUDY / 'frozen'
        model = json.loads((frozen / 'logit-portable.json').read_text(encoding='utf-8'))
        protocol = checked(frozen / 'protocol.json')['payload']
        self.assertEqual(model['features'], protocol['features'])
        self.assertEqual(model['sourceSha256'], protocol['models']['logit']['sha256'])
        self.assertEqual(model['sourceSha256'], hashlib.sha256((frozen / 'logit.joblib').read_bytes()).hexdigest())
        for path in sorted((STUDY / 'releases').glob('????-??-??.json')):
            release = checked(path)['payload']
            for row, expected in zip(release['candidates'], release['scores']['logit'], strict=True):
                with self.subTest(release=path.stem, fid=row['fid']):
                    self.assertAlmostEqual(model_score(row['triage_features']), expected, places=12)

    def test_rejects_incomplete_and_nonfinite_features(self):
        for features in ([0] * 29, [0] * 29 + [float('inf')]):
            with self.assertRaises(ValueError):
                model_score(features)

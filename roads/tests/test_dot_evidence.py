import gzip
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs


ROADS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROADS))
spec = importlib.util.spec_from_file_location('dot_evidence', ROADS / 'dot-evidence.py')
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


LAYER = 'https://example.test/MapServer/0'
CONFIG = {
    'url': LAYER,
    'where': 'SIGNED = 1',
    'evidence_where': 'ACTIVE = 1',
    'fields': 'route,kind,name',
    'evidence_fields': ['county', 'segment'],
    'printed': [{'field': 'kind+route', 'match': r'^I 0*(\d+)$', 'out': 'I-$1'}],
}
METADATA = {
    'geometryType': 'esriGeometryPolyline',
    'name': 'Road segments',
    'editingInfo': {'lastEditDate': 123},
    'maxRecordCount': 1,
    'fields': [
        {'name': 'OID', 'type': 'esriFieldTypeOID'},
        *[{'name': field, 'type': 'esriFieldTypeString'} for field in ('ROUTE', 'KIND', 'NAME', 'COUNTY', 'SEGMENT')],
    ],
}
PATHS = [[[-76.79, 40.21], [-76.78, 40.22]]]
INTERSTATE = {'OID': 1, 'ROUTE': '0283', 'KIND': 'I', 'NAME': 'Interstate 283', 'COUNTY': '22', 'SEGMENT': '0010'}
OTHER = {'OID': 2, 'ROUTE': '0300', 'KIND': 'PA', 'NAME': 'PA 283', 'COUNTY': '22', 'SEGMENT': '0011'}


def feature(attributes):
    return {'attributes': attributes, 'geometry': {'paths': PATHS}}


class DotEvidenceTest(unittest.TestCase):
    def test_export_keeps_the_original_fields_and_unformatted_roads(self):
        read = Mock(side_effect=[
            METADATA, {'objectIds': [2, 1]}, {'count': 2},
            {'features': [feature(INTERSTATE)]}, {'features': [feature(OTHER)]},
        ])
        with patch.object(evidence, 'read', read), patch.object(evidence.dot, 'recipe', return_value=CONFIG):
            with tempfile.TemporaryDirectory() as directory:
                out = Path(directory)
                self.assertTrue(evidence.export('PA', out, [-77., 40., -76., 41.], None))
                with gzip.open(out / 'PA.jsonl.gz', 'rt') as file:
                    rows = [json.loads(line) for line in file]

        self.assertEqual(rows, [
            {
                'type': 'layer', 'state': 'PA', 'layer': 0, 'url': LAYER, 'name': 'Road segments',
                'where': 'ACTIVE = 1', 'bbox': [-77., 40., -76., 41.], 'objectIdField': 'OID',
                'fields': ['OID', 'ROUTE', 'KIND', 'NAME', 'COUNTY', 'SEGMENT'],
                'lastEditDate': 123, 'exported': 2, 'matched': 2, 'sampleLimit': None, 'wkid': 4326,
            },
            {'type': 'feature', 'state': 'PA', 'layer': 0, 'objectId': 1, 'attributes': INTERSTATE,
             'printed': 'I-283', 'paths': PATHS},
            {'type': 'feature', 'state': 'PA', 'layer': 0, 'objectId': 2, 'attributes': OTHER,
             'printed': None, 'paths': PATHS},
        ])
        scope = read.call_args_list[1].kwargs
        self.assertEqual(scope['where'], 'ACTIVE = 1')
        self.assertEqual(json.loads(scope['geometry']), {
            'xmin': -77., 'ymin': 40., 'xmax': -76., 'ymax': 41., 'spatialReference': {'wkid': 4326},
        })

    def test_sample_keeps_the_total_and_honors_overridden_fields_per_layer(self):
        read = Mock(side_effect=[
            METADATA, {'objectIds': [1, 2]}, {'count': 2}, {'features': [feature(INTERSTATE)]},
            METADATA, {'objectIds': [2]}, {'count': 1}, {'features': [feature(OTHER)]},
        ])
        recipe = {**CONFIG, 'parts': [{}, {'url': f'{LAYER}/other', 'evidence_where': 'SECONDARY = 1'}]}
        with patch.object(evidence, 'read', read), patch.object(evidence.dot, 'recipe', return_value=recipe):
            with tempfile.TemporaryDirectory() as directory:
                self.assertTrue(evidence.export('PA', Path(directory), None, 1))
                with gzip.open(Path(directory) / 'PA.jsonl.gz', 'rt') as file:
                    rows = [json.loads(line) for line in file]
        self.assertEqual([(r['type'], r['layer']) for r in rows], [
            ('layer', 0), ('feature', 0), ('layer', 1), ('feature', 1),
        ])
        self.assertEqual([(r['matched'], r['exported'], r['sampleLimit']) for r in rows if r['type'] == 'layer'], [
            (2, 1, 1), (1, 1, 1),
        ])
        self.assertEqual(rows[2]['where'], 'SECONDARY = 1')

    def test_incomplete_page_preserves_the_last_export(self):
        read = Mock(side_effect=[METADATA, {'objectIds': [1]}, {'count': 1}, {'features': []}])
        with patch.object(evidence, 'read', read), patch.object(evidence.dot, 'recipe', return_value=CONFIG):
            with tempfile.TemporaryDirectory() as directory:
                out = Path(directory)
                target = out / 'PA.jsonl.gz'
                target.write_bytes(b'previous')
                self.assertFalse(evidence.export('PA', out, None, None))
                self.assertEqual(target.read_bytes(), b'previous')
                self.assertEqual(list(out.iterdir()), [target])

    def test_truncated_id_listing_is_refused(self):
        with patch.object(evidence, 'read', side_effect=[METADATA, {'objectIds': [1]}, {'count': 2}]):
            with self.assertRaisesRegex(ValueError, 'expected 2 unique records, received 1 IDs'):
                list(evidence.records(CONFIG, None, None))

    def test_missing_configured_field_is_refused(self):
        with patch.object(evidence, 'read', return_value=METADATA):
            with self.assertRaisesRegex(ValueError, 'missing fields unlisted'):
                list(evidence.records({**CONFIG, 'evidence_fields': ['unlisted']}, None, None))

    def test_large_feature_batch_uses_post_and_preserves_the_ids(self):
        ids = ','.join(str(i) for i in range(1000000, 1000250))
        with patch.object(evidence, 'urlopen', return_value=io.BytesIO(b'{"features":[]}')) as urlopen:
            self.assertEqual(evidence.read(f'{LAYER}/query', objectIds=ids), {'features': []})
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), 'POST')
        self.assertEqual(request.full_url, f'{LAYER}/query')
        self.assertEqual(parse_qs(request.data.decode()), {'objectIds': [ids], 'f': ['json']})


if __name__ == '__main__':
    unittest.main()

#!/usr/bin/env python3
"""Export public DOT route records for review, one gzip JSONL file per jurisdiction."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import dot


RECIPES = Path(dot.HERE) / 'dot-recipes'


def read(url, **params):
    encoded = urlencode({**params, 'f': 'json'})
    headers = {'User-Agent': 'RouteAll public DOT route evidence'}
    # Some ArcGIS hosts reject long GET URLs for feature ID lists.
    if len(url) + len(encoded) > 1800:
        request = Request(url, data=encoded.encode('ascii'), headers=headers)
    else:
        request = Request(f'{url}?{encoded}', headers=headers)
    with urlopen(request, timeout=45) as response:
        document = json.load(response)
    if 'error' in document:
        raise ValueError(f"{url}: {document['error']['message']}")
    return document


def field_names(config, metadata):
    available = {field['name'].casefold(): field['name'] for field in metadata['fields']}
    oid = next(field['name'] for field in metadata['fields'] if field['type'] == 'esriFieldTypeOID')
    requested = [oid, *config['fields'].split(','), *config.get('evidence_fields', [])]
    missing = sorted({field for field in requested if field.casefold() not in available})
    if missing:
        raise ValueError(f"{config['url']}: missing fields {', '.join(missing)}")
    return oid, list(dict.fromkeys(available[field.casefold()] for field in requested))


def request_scope(where, bbox):
    if not bbox:
        return {'where': where}
    west, south, east, north = bbox
    geometry = {'xmin': west, 'ymin': south, 'xmax': east, 'ymax': north, 'spatialReference': {'wkid': 4326}}
    return {
        'where': where,
        'geometry': json.dumps(geometry),
        'geometryType': 'esriGeometryEnvelope',
        'inSR': 4326,
        'spatialRel': 'esriSpatialRelIntersects',
    }


def records(config, bbox, sample):
    url = config['url']
    metadata = read(url)
    if metadata.get('geometryType') != 'esriGeometryPolyline':
        raise ValueError(f'{url}: expected a polyline layer')
    oid, fields = field_names(config, metadata)
    query = f'{url}/query'
    where = config.get('evidence_where', config['where'])
    scope = request_scope(where, bbox)
    ids = sorted(read(query, **scope, returnIdsOnly='true')['objectIds'] or [])
    matched = read(query, **scope, returnCountOnly='true')['count']
    if len(ids) != matched or len(set(ids)) != matched:
        raise ValueError(f'{url}: expected {matched} unique records, received {len(ids)} IDs')
    if not bbox and not ids:
        raise ValueError(f'{url}: the statewide query returned no records')
    selected = ids if sample is None else ids[:sample]
    yield {
        'type': 'layer', 'url': url, 'name': metadata['name'], 'where': where,
        'bbox': bbox, 'fields': fields, 'objectIdField': oid,
        'lastEditDate': (metadata.get('editingInfo') or {}).get('lastEditDate'),
        'matched': matched, 'exported': len(selected), 'sampleLimit': sample, 'wkid': 4326,
    }
    page_size = min(200, metadata.get('maxRecordCount') or 200)
    for offset in range(0, len(selected), page_size):
        wanted = selected[offset:offset + page_size]
        page = read(
            query, where=where, objectIds=','.join(map(str, wanted)),
            outFields=','.join(fields), returnGeometry='true', outSR=4326,
        )
        features = page['features']
        features.sort(key=lambda f: f['attributes'][oid])
        if [feature['attributes'][oid] for feature in features] != wanted:
            raise ValueError(f'{url}: incomplete page starting at object ID {wanted[0]}')
        for feature in features:
            attributes = feature['attributes']
            # Existing rules may use a different spelling or case for a source field.
            lookup = {key.casefold(): value for key, value in attributes.items()}
            rule_fields = {key: lookup[key.casefold()] for key in config['fields'].split(',')}
            yield {
                'type': 'feature', 'objectId': attributes[oid], 'attributes': attributes,
                'printed': dot.printed_of(config, rule_fields),
                'paths': (feature.get('geometry') or {}).get('paths', []),
            }


def export(state, out, bbox, sample):
    recipe = dot.recipe(state)
    target = out / f'{state}.jsonl.gz'
    with NamedTemporaryFile(dir=out, delete=False) as tmp:
        staging = Path(tmp.name)
    try:
        summary = []
        with staging.open('wb') as file, gzip.GzipFile(filename='', fileobj=file, mode='wb', mtime=0) as stream:
            for ordinal, part in enumerate(recipe.get('parts', [{}])):
                for record in records({**recipe, **part}, bbox, sample):
                    if record['type'] == 'layer':
                        summary.append((record['exported'], record['matched']))
                    line = json.dumps({'state': state, 'layer': ordinal, **record}, sort_keys=True, separators=(',', ':'))
                    stream.write((line + '\n').encode('utf-8'))
        os.replace(staging, target)
        print(f'{state}: {len(summary)} layers, {sum(x for x, _ in summary)}/{sum(n for _, n in summary)} records → {target}', flush=True)
        return True
    except (KeyError, OSError, StopIteration, TypeError, ValueError) as error:
        print(f'{state}: {error}', file=sys.stderr, flush=True)
        return False
    finally:
        staging.unlink(missing_ok=True)


def main():
    states = sorted(path.stem for path in RECIPES.glob('[A-Z][A-Z].json'))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('states', nargs='+', metavar='STATE', help='jurisdiction codes, or all')
    parser.add_argument('--out', required=True, type=Path, help='output directory')
    parser.add_argument('--bbox', nargs=4, type=float, metavar=('WEST', 'SOUTH', 'EAST', 'NORTH'))
    parser.add_argument('--sample', type=int, help='maximum features per source layer')
    args = parser.parse_args()
    chosen = states if args.states == ['all'] else list(dict.fromkeys(code.upper() for code in args.states))
    if unknown := sorted(set(chosen) - set(states)):
        parser.error(f'unknown jurisdictions: {", ".join(unknown)}')
    if args.sample is not None and args.sample < 1:
        parser.error('--sample must be positive')
    if args.bbox:
        west, south, east, north = args.bbox
        if len(chosen) != 1 or not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
            parser.error('--bbox requires one jurisdiction and a valid WGS84 bounding box')
    args.out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda state: export(state, args.out, args.bbox, args.sample), chosen))
    return 0 if all(results) else 1


if __name__ == '__main__':
    sys.exit(main())

"""Print six SRM KB/KV residual summaries and persist incremental cache."""
import argparse
import sys
import json

from services.residual_features import ResidualFeatureStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image')
    parser.add_argument('--store', help='Cache directory; default data/image_features')
    parser.add_argument('--groups', nargs='+', choices=['kb', 'kv'], default=['kb', 'kv'])
    parser.add_argument('--spatial', action='store_true', help='Print JSON with maps, local statistics and all ranked candidates')
    args = parser.parse_args()
    try:
        store = ResidualFeatureStore(args.store)
        if args.spatial:
            print(json.dumps(store.extract_spatial(args.image, args.groups), ensure_ascii=False, indent=2))
            return 0
        values = store.extract(args.image, args.groups)
        for name, value in values.items():
            print(f'{name}: {value:.12g}')
        return 0
    except Exception as error:
        print(f'Incomplete: {error}; completed groups remain cached', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

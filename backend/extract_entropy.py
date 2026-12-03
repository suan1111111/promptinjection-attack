"""Print cached Jedi local entropy and candidate region statistics."""
import argparse
import sys
import json
from services.entropy_features import EntropyFeatureStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image')
    parser.add_argument('--store')
    parser.add_argument('--spatial', action='store_true', help='Print JSON with raw masks, local statistics and all ranked candidates')
    args = parser.parse_args()
    try:
        store = EntropyFeatureStore(args.store)
        if args.spatial:
            print(json.dumps(store.extract_spatial(args.image), ensure_ascii=False, indent=2))
            return 0
        for name, value in store.extract(args.image).items():
            print(f'{name}: {value:.12g}')
        return 0
    except Exception as error:
        print(f'Incomplete: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

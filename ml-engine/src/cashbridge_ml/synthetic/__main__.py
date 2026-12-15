"""Generate a complete dataset into a new directory."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from .generator import Sizes, generate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/raw/synthetic"))
    parser.add_argument("--seed", type=int, default=42)
    for name, default in vars(Sizes()).items():
        parser.add_argument(f"--{name}", type=int, default=default)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output directory to preserve the existing dataset.")
    try:
        sizes = Sizes(**{key: getattr(args, key) for key in vars(Sizes())})
    except ValueError as exc:
        parser.error(str(exc))
    tables = generate(args.seed, sizes)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output.parent) as staging:
        bundle = Path(staging) / "dataset"
        bundle.mkdir()
        for name, frame in tables.items():
            frame.to_csv(bundle / f"{name}.csv", index=False)
        bundle.rename(args.output)
    for name, frame in tables.items():
        print(f"{name}.csv  {len(frame):,} rows")


if __name__ == "__main__":
    main()

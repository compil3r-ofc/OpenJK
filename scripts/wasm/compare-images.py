#!/usr/bin/env python3
"""Compare a screenshot from the WebAssembly build with the native reference.

Both images are reduced to a coarse grid first, so differences in texture
filtering and anti-aliasing between GL implementations do not count, while a
missing element, wrong colours or a blank frame do.

Exit status is 0 when the images are close enough.
"""

import argparse
import sys

from PIL import Image, ImageChops, ImageStat


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference")
    parser.add_argument("candidate")
    parser.add_argument("--max-mean", type=float, default=6.0,
                        help="largest allowed mean difference per channel, 0-255 (default %(default)s)")
    parser.add_argument("--max-cell", type=float, default=60.0,
                        help="largest allowed difference of any grid cell, 0-255 (default %(default)s)")
    parser.add_argument("--grid", type=int, default=40,
                        help="grid cells across the image width (default %(default)s)")
    args = parser.parse_args()

    reference = Image.open(args.reference).convert("RGB")
    candidate = Image.open(args.candidate).convert("RGB")
    if reference.size != candidate.size:
        print(f"FAIL  sizes differ: {reference.size} vs {candidate.size}")
        return 1

    width, height = reference.size
    grid = (args.grid, max(1, round(args.grid * height / width)))
    diff = ImageChops.difference(reference.resize(grid, Image.BOX), candidate.resize(grid, Image.BOX))
    mean = sum(ImageStat.Stat(diff).mean) / 3
    worst = max(high for _low, high in diff.getextrema())

    ok = mean <= args.max_mean and worst <= args.max_cell
    print(f"{'PASS' if ok else 'FAIL'}  mean difference {mean:.2f} (limit {args.max_mean}), "
          f"worst cell {worst} (limit {args.max_cell})  {args.candidate} vs {args.reference}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

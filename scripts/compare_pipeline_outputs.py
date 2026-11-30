#!/usr/bin/env python3
"""Compare the mutation calls in two pipeline result archives.

Use after changing something the pipeline runs on (for example the Batch VM
image) to check that the same input still gives the same calls.

    python3 scripts/compare_pipeline_outputs.py BASELINE.tar.gz NEW.tar.gz

The archives themselves are never byte-identical (timestamps, logs), so only
the call files are compared: by default every *.gd file, matched by its path
inside the archive. Lines starting with "#" are headers; a header difference
is reported but does not count as a difference in the calls.

Exit status: 0 = calls identical, 1 = calls differ, 2 = usage or read error.
Nothing is extracted to disk.
"""
import argparse
import difflib
import sys
import tarfile


def read_members(archive, extensions):
    """Return {path inside archive: list of text lines} for matching files."""
    found = {}
    with tarfile.open(archive, "r:*") as tar:
        for member in tar:
            if not member.isfile() or not member.name.endswith(extensions):
                continue
            data = tar.extractfile(member).read()
            found[member.name] = data.decode("utf-8", errors="replace").splitlines()
    return found


def split_lines(lines):
    header = [line for line in lines if line.startswith("#")]
    body = [line for line in lines if not line.startswith("#")]
    return header, body


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("baseline", help="result archive from the known-good run")
    parser.add_argument("new", help="result archive from the run to check")
    parser.add_argument("--ext", action="append", default=None,
                        help="file extension to compare (repeatable, default: .gd)")
    parser.add_argument("--max-diff-lines", type=int, default=40,
                        help="diff lines to print per file (default: 40)")
    args = parser.parse_args()
    extensions = tuple(args.ext or [".gd"])

    try:
        base = read_members(args.baseline, extensions)
        new = read_members(args.new, extensions)
    except (OSError, tarfile.TarError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if not base:
        print(f"error: no {'/'.join(extensions)} files in the baseline archive",
              file=sys.stderr)
        return 2

    only_base = sorted(set(base) - set(new))
    only_new = sorted(set(new) - set(base))
    identical, header_only, differing = [], [], []

    for name in sorted(set(base) & set(new)):
        base_header, base_body = split_lines(base[name])
        new_header, new_body = split_lines(new[name])
        if base_body != new_body:
            differing.append(name)
            print(f"\nDIFFERENT: {name} "
                  f"({len(base_body)} lines in baseline, {len(new_body)} in new)")
            diff = list(difflib.unified_diff(base_body, new_body, "baseline", "new",
                                             lineterm="", n=0))
            for line in diff[:args.max_diff_lines]:
                print("  " + line)
            if len(diff) > args.max_diff_lines:
                print(f"  ... {len(diff) - args.max_diff_lines} more diff lines")
        elif base_header != new_header:
            header_only.append(name)
        else:
            identical.append(name)

    for label, names in (("only in baseline", only_base), ("only in new", only_new)):
        for name in names:
            print(f"MISSING ({label}): {name}")

    print(f"\nCompared {len(set(base) & set(new))} files "
          f"({', '.join(extensions)}): {len(identical)} identical, "
          f"{len(header_only)} header-only differences, {len(differing)} different, "
          f"{len(only_base)} only in baseline, {len(only_new)} only in new")
    if header_only:
        print("Header-only differences (calls identical): " + ", ".join(header_only))

    if differing or only_base or only_new:
        print("RESULT: calls DIFFER")
        return 1
    print("RESULT: calls identical")
    return 0


if __name__ == "__main__":
    sys.exit(main())

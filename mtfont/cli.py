"""Offline MTFont command line. Inputs and visual evidence live outside the checkout."""

import argparse
import hashlib
import json
import os
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile

from .charset import format_ranges, parse_ranges
from .decoder import Pack
from .metrics import compare_bitmaps
from .model import quantize
from .native import NativePack, Raster, Source
from .sheet import proof_html

ROOT = Path(__file__).resolve().parents[1]


def _destination(path, suffix, *inputs):
    path = Path(path)
    if path.is_symlink() or path.suffix.lower() != suffix:
        raise ValueError(f"use a regular {suffix} destination")
    path = path.resolve()
    if ROOT in path.parents:
        raise ValueError("keep font packs and proofs outside this checkout")
    if any(p and Path(p).resolve() == path for p in inputs):
        raise ValueError("destination aliases an input")
    return path


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(content)
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _han(cp):
    return 0x3400 <= cp <= 0x4DBF or 0x4E00 <= cp <= 0x9FFF


def _summary(codes):
    return {"characters": len(codes), "han_basic_and_a": sum(map(_han, codes))}


def _stats(pack):
    return {
        **_summary(list(pack.codes())),
        "format": pack.format,
        "ranges": len(pack.ranges),
        "templates": len(pack.templates),
        "grid": pack.grid,
        "metrics": asdict(pack.metrics),
        "bytes": sum(pack.sizes.values()),
        "sections": pack.sizes,
    }


def _requested(args, available):
    if getattr(args, "coverage_from", None):
        with Source(args.coverage_from) as src:
            codes = src.codes
    elif args.ranges is not None:
        codes = parse_ranges(args.ranges)
    elif args.text is not None:
        codes = set(map(ord, args.text))
    else:
        codes = available
    missing = codes - available
    if missing:
        sample = format_ranges(sorted(missing)[:12])
        raise ValueError(f"{len(missing)} code points unavailable, including {sample}")
    if not codes:
        raise ValueError("empty character selection")
    return sorted(codes)


def inspect(args):
    with args.file.open("rb") as f:
        magic = f.read(4)
    if magic.startswith(b"MTF"):
        if args.weight is not None:
            raise ValueError("weight is fixed in an MTFont pack")
        p = Pack(args.file.read_bytes())
        info = _stats(p)
        if args.metadata:
            info["metadata"] = p.metadata
        codes = list(p.codes())
    else:
        with Source(args.file, args.weight) as src:
            codes = src.codes
            info = {**_summary(codes), "metrics": asdict(src.metrics), "bytes": len(src.data)}
    if args.list_ranges:
        info["coverage"] = format_ranges(codes)
    return info


def analyze(args):
    with Source(args.file, args.weight) as src:
        codes = _requested(args, src.codes)
        points, contours, rectangles = [], [], 0
        advances = Counter()
        for cp in codes:
            glyph = src.outline(cp).glyph()
            glyph.check()
            advances[glyph.advance] += 1
            points.append(sum(map(len, glyph.contours)))
            contours.append(len(glyph.contours))
            for c in glyph.contours:
                if (
                    len(c) == 4
                    and all(t == 1 for _, _, t in c)
                    and c[0][1] == c[1][1]
                    and c[1][0] == c[2][0]
                    and c[2][1] == c[3][1]
                    and c[3][0] == c[0][0]
                ):
                    rectangles += 1
        return {
            **_summary(codes),
            "points": sum(points),
            "max_points": max(points),
            "empty": points.count(0),
            "contours": sum(contours),
            "max_contours": max(contours),
            "rectangle_records": rectangles,
            "common_advances": advances.most_common(5),
        }


def build(args):
    from .encoder import build_pack

    out = _destination(args.output, ".mtf", args.file, args.coverage_from, args.notice)
    with Source(args.file, args.weight) as src:
        codes = _requested(args, src.codes)
        glyphs = {cp: src.outline(cp).glyph() for cp in codes}
        metrics = src.metrics
        meta = {"source_sha256": hashlib.sha256(src.data).hexdigest(), "weight": args.weight}
    empty_han = [cp for cp in codes if _han(cp) and not glyphs[cp].contours]
    if empty_han:
        raise ValueError(f"empty Han outline at U+{empty_han[0]:04X}, check input format")
    if args.notice:
        meta["notice"] = args.notice.read_text(encoding="utf-8")
    grid = metrics.units if args.grid == "native" else int(args.grid)
    fit_codes = set()
    if args.fit_ranges is not None:
        fit_codes = parse_ranges(args.fit_ranges).intersection(codes)
        meta["fit_ranges"] = format_ranges(fit_codes)
    data, plan = build_pack(
        metrics,
        glyphs,
        optimize=args.optimize or args.fit_ranges is not None,
        fit_codes=fit_codes,
        grid=grid,
        target=args.target,
        metadata=json.dumps(meta, ensure_ascii=False, sort_keys=True),
    )
    p, native = Pack(data), NativePack(data)
    if codes != list(p.codes()) or metrics != p.metrics:
        raise ValueError("coverage or metrics changed")
    for i, cp in enumerate(codes):
        expected = (
            plan.glyph(i, glyphs[cp].advance)
            if cp in fit_codes and plan is not None
            else quantize(glyphs[cp], metrics.units, grid)
        )
        if native.outline(cp).glyph() != expected:
            raise ValueError(f"round-trip mismatch at U+{cp:04X}")
    _write(out, data)
    return {**_stats(p), "sha256": hashlib.sha256(data).hexdigest(), "verified": len(codes)}


def verify(args):
    data = args.file.read_bytes()
    p, native = Pack(data), NativePack(data)
    points = 0
    for cp in p.codes():
        glyph = p.glyph(cp)
        if native.outline(cp).glyph() != glyph:
            raise ValueError(f"different C and Python outlines at U+{cp:04X}")
        points += sum(map(len, glyph.contours))
    return {**_stats(p), "verified": p.count, "points": points}


def _sizes(value):
    try:
        sizes = list(dict.fromkeys(int(v) for v in value.split(",")))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected comma-separated pixel sizes") from exc
    if any(not 1 <= n <= 1024 for n in sizes):
        raise argparse.ArgumentTypeError("size must be in 1..1024")
    return sizes


def _error_summary(pairs):
    pairs.sort()
    n = len(pairs)
    return {
        "mean": sum(x for x, _ in pairs) / n,
        "p95": pairs[(95 * n - 1) // 100][0],
        "max": pairs[-1][0],
        "worst": f"U+{pairs[-1][1]:04X}",
    }


def compare(args):
    out = _destination(args.output, ".html", args.file, args.source) if args.output else None
    if not 1 <= args.limit <= 512:
        raise ValueError("proof sheet limit must be in 1..512")
    data = args.file.read_bytes()
    p, native = Pack(data), NativePack(data)
    codes = _requested(args, set(p.codes()))
    stats = {}
    samples = []

    with Source(args.source, args.weight) as src:
        missing = set(codes) - src.codes
        if missing:
            raise ValueError(f"reference lacks U+{min(missing):04X}")
        units = src.metrics.units

        def diff(cp, px):
            ref = src.render(src.outline(cp), px, units, units, reference=True)
            got = src.render(
                native.outline(cp),
                px,
                p.metrics.units,
                p.grid,
                reference=args.renderer == "freetype",
            )
            return compare_bitmaps(ref, got)

        for px in args.sizes:
            errors, han, blank, lost, gained = [], [], 0, 0, 0
            for cp in codes:
                d = diff(cp, px)
                ref_ink, got_ink = any(d.reference), any(d.candidate)
                blank += not got_ink
                lost += ref_ink and not got_ink
                gained += got_ink and not ref_ink
                errors.append((d.ink_error, cp))
                if _han(cp):
                    han.append(errors[-1])
            if out:
                samples.extend((e, cp, px) for e, cp in errors)
            stats[px] = {
                "ink_error": _error_summary(errors),
                "blank": blank,
                "lost_ink": lost,
                "unexpected_ink": gained,
            }
            if han:
                stats[px]["han_ink_error"] = _error_summary(han)
        if out:
            if len(samples) > args.limit:
                samples = sorted(samples, reverse=True)[: args.limit]
            rows = []
            pixels = 0
            for _, cp, px in samples:
                d = diff(cp, px)
                pixels += len(d.delta)
                if pixels > 16 * 1024 * 1024:
                    raise ValueError("proof too large, reduce --limit or --sizes")
                rows.append((cp, px, d))
            _write(out, proof_html(f"MTFont · {p.grid} units per em", rows).encode())
    return {**_summary(codes), "grid": p.grid, "renderer": args.renderer, "sizes": stats}


def render(args):
    out = _destination(args.output, ".pgm", args.file)
    if len(args.text) != 1:
        raise ValueError("render takes exactly one Unicode character")
    data = args.file.read_bytes()
    p = Pack(data)
    cp = ord(args.text)
    try:
        glyph = NativePack(data).outline(cp)
    except KeyError:
        raise ValueError(f"missing U+{cp:04X}") from None
    with Raster() as renderer:
        image = renderer.render(glyph, args.size, p.metrics.units, p.grid)
    w, h = image.width, image.height
    body = bytes(255 - v for v in image.pixels) if w and h else b"\xff"
    if not w or not h:
        w = h = 1
    _write(out, f"P5\n{w} {h}\n255\n".encode() + body)
    return dict(left=image.left, top=image.top, width=image.width, height=image.height)


def _selection(parser, coverage=True):
    group = parser.add_mutually_exclusive_group()
    if coverage:
        group.add_argument(
            "--coverage-from", type=Path, help="use only this font's Unicode map"
        )
    group.add_argument("--ranges", help="comma-separated hexadecimal intervals")
    group.add_argument("--text", help="use the scalars in this string")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="mtfont", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for fn, description in (
        (inspect, "show input or pack statistics"),
        (analyze, "survey outline geometry"),
        (build, "compress a source and verify each glyph with the C decoder"),
        (verify, "cross-check all C and Python outlines"),
        (render, "draw one packed glyph as a PGM"),
        (compare, "measure aligned grayscale differences and make an optional offline proof"),
    ):
        cmd = commands.add_parser(fn.__name__, help=description)
        cmd.set_defaults(run=fn)
        cmd.add_argument("file", type=Path)
        if fn in (inspect, analyze, build, compare):
            cmd.add_argument("--weight", type=int, help="source variable font wght value")
        if fn in (analyze, build, compare):
            _selection(cmd, fn != compare)
        if fn == inspect:
            cmd.add_argument("--list-ranges", action="store_true")
            cmd.add_argument("--metadata", action="store_true")
        elif fn == build:
            cmd.add_argument("--grid", default="256", help="units per em or native")
            cmd.add_argument(
                "--compact",
                action="store_true",
                help="accepted for existing scripts, builds always emit MTF2",
            )
            cmd.add_argument(
                "--optimize",
                action="store_true",
                help="search for a smaller pack without changing quantized outlines",
            )
            cmd.add_argument(
                "--fit-ranges",
                help="allow lossy curve fitting in these hexadecimal intervals, implies --optimize",
            )
            cmd.add_argument("--target", type=int, default=48, help="predictor cluster size")
            cmd.add_argument("--notice", type=Path, help="embed UTF-8 font notice and license")
            cmd.add_argument("-o", "--output", type=Path, required=True)
        elif fn == render:
            cmd.add_argument("text")
            cmd.add_argument("--size", type=int, default=24)
            cmd.add_argument("-o", "--output", type=Path, required=True)
        elif fn == compare:
            cmd.add_argument("source", type=Path)
            cmd.add_argument(
                "--renderer",
                choices=("mtfont", "freetype"),
                default="mtfont",
                help="render the packed candidate with MTFont or the reference renderer",
            )
            cmd.add_argument("--sizes", type=_sizes, default=[24])
            cmd.add_argument("--limit", type=int, default=64, help="maximum proof rows")
            cmd.add_argument("-o", "--output", type=Path, help="write an HTML proof")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(args.run(args), indent=2, ensure_ascii=False))
    except (OSError, ValueError, ImportError) as exc:
        parser.error(str(exc))

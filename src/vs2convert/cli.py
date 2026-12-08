#!/usr/bin/env python3
"""vs2convert - convert Shadertoy, ISF and GLSLSandbox shaders to VS-2 .frag.

A thin shell over :func:`vs2convert.api.convert`: it reads the source, prints
the verdict, and writes the file. All conversion decisions live in the API.
"""

import argparse
import json
import re
import shlex
import sys
import textwrap
from pathlib import Path
from urllib.parse import urlencode

from . import __version__, api
from .core.audio import BandSpec
from .core.detector import detect_format
from .core.report import Reporter
from .core.shadertoy_meta import load_meta

# Where a declined conversion is reported. Kept in one place: it is printed
# on every decline, so it must be right.
ISSUES_URL = "https://github.com/andrewpmiller/vs2convert/issues/new"

# `--bass 40-150`: a non-negative low bound and a higher high bound.
_BAND_RANGE_RE = re.compile(
    r'\s*(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)\s*')


def main():
    parser = argparse.ArgumentParser(
        prog="vs2convert",
        description="Convert a Shadertoy, ISF or GLSLSandbox shader to a "
                    "VS-2 .frag file.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Exit codes:
  0  converted (always validated) and, if requested, rendered
  1  declined, or the input/metadata could not be read - includes
     validation failure and a failed render check
  2  render verification unavailable, or bad command-line usage
  3  the source is not suitable for conversion
  4  could not write the output (missing directory, write error, would
     overwrite the input)
  5  --strict, and the conversion was UNVERIFIED

Pass metadata:
  --meta FILE                     explicit JSON file
  <stem>.stmeta.json beside the source (or a lone *.stmeta.json in its dir)
  an inline /*{...}*/ JSON block at the top of the source
  Precedence: --meta, then sidecar, then inline. Only Shadertoy-style
  sources consult it.

Examples:
  vs2convert shader.fs                    # writes shader.frag beside it
  vs2convert shader.fs --audio            # also writes shader_audio.frag
  vs2convert shader.fs out.frag --verify
  cat shader.glsl | vs2convert - out.frag  # stdin needs an explicit output
""")
    parser.add_argument("source", metavar="SOURCE",
                        help="Shader file, or - to read stdin")
    parser.add_argument("output", nargs="?",
                        help="Output .frag (default: <source stem>.frag "
                             "beside the input; required with stdin)")
    parser.add_argument("--verify", action="store_true",
                        help="Render headlessly and print metrics (needs "
                             "vs2convert[render])")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print the shader instead of writing it")
    parser.add_argument("--audio", action="store_true",
                        help="Also write <name>_audio.frag: the same shader "
                             "with a react knob and one band-driven knob "
                             "(needs an explicit output with stdin)")
    parser.add_argument("--bass", metavar="LO-HI",
                        help="Bass band in Hz for --audio (default 40-150)")
    parser.add_argument("--mid", metavar="LO-HI",
                        help="Mid band in Hz for --audio (default 250-2000)")
    parser.add_argument("--high", metavar="LO-HI",
                        help="High band in Hz for --audio (default 4000-12000)")
    parser.add_argument("--react", metavar="KNOB=BAND:STRENGTH[,...]",
                        action="append",
                        help="Drive a knob from the bands in the --audio file, "
                             "e.g. glow=bass:1,mid:0.5 (repeatable; default "
                             "bass drives the first knob at 1.0)")
    parser.add_argument("--force", action="store_true",
                        help="Convert past a capability gate (not past HLSL)")
    parser.add_argument("--meta", metavar="FILE",
                        help="Shadertoy pass/channel metadata JSON")
    parser.add_argument("--strict", action="store_true",
                        help="Exit 5 if the conversion is only UNVERIFIED")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="Show every step and the full text of each note")
    parser.add_argument("--version", action="version",
                        version="%(prog)s " + __version__)
    args = parser.parse_args()

    if args.audio and args.dry_run:
        parser.error("--audio writes two files; it cannot be combined with "
                     "--dry-run")
    if not args.audio:
        stray = [flag for flag, value in (
            ("--bass", args.bass), ("--mid", args.mid),
            ("--high", args.high), ("--react", args.react))
            if value is not None]
        if stray:
            parser.error("%s only applies with --audio" % ", ".join(stray))

    audio_options = None
    if args.audio:
        base = BandSpec()
        audio_options = {
            'bands': BandSpec(
                bass=_band_range(parser, "--bass", args.bass, base.bass),
                mid=_band_range(parser, "--mid", args.mid, base.mid),
                high=_band_range(parser, "--high", args.high, base.high)),
            'drives': _react_specs(parser, args.react),
        }

    # --dry-run's contract is `the shader on stdout`, so the run's own
    # output goes to stderr. Otherwise `vs2convert --dry-run x > out.frag`
    # writes a file whose first lines are the status banner, and that is
    # not valid GLSL.
    r = Reporter(verbose=args.verbose,
                 stream=sys.stderr if args.dry_run else None)

    # --- read -----------------------------------------------------------------
    if args.source == "-":
        source = sys.stdin.read()
        source_path = None
        name = "stdin"
        if not args.output:
            parser.error("OUTPUT is required when reading from stdin")
        r.step("reading stdin")
    else:
        source_path = Path(args.source)
        name = source_path.name
        if not source_path.exists():
            _fail(r, name, "input not found", [str(source_path)],
                  "check the path", 1)
        source = source_path.read_text(encoding="utf-8")
        r.step("reading %s" % source_path)

    # --- metadata -------------------------------------------------------------
    # Pass metadata is a Shadertoy concept. Loading it for every format made
    # an ISF header look like pass metadata and let a stray .stmeta.json
    # abort an ISF conversion.
    meta = None
    try:
        fmt = detect_format(source).get("format")
    except Exception:
        fmt = None
    if fmt in ("Shadertoy", "PlainGLSL"):
        try:
            meta, meta_from = load_meta(
                str(source_path) if source_path else None, source, args.meta)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            _fail(r, name, "could not read pass metadata", [str(exc)],
                  "fix or omit --meta", 1)
        if meta:
            r.step("pass metadata from %s" % meta_from)
    elif args.meta:
        r.note("ignoring --meta: only Shadertoy sources use pass metadata")

    # --- convert --------------------------------------------------------------
    r.step("converting")
    result = api.convert(source, name=source_path.stem if source_path else "stdin",
                         force=args.force, meta=meta,
                         emit_audio_pair=args.audio,
                         audio_options=audio_options)

    if not result.ok:
        _report_decline(r, name, result, source, sys.argv[1:])
        sys.exit(3 if any(x.stage == "suitability" for x in result.rejections)
                 else 1)

    if args.audio:
        _check_react_knobs(parser, audio_options['drives'], result.params)

    for item in result.baked:
        r.note("baked: %s" % item)
    for item in result.warnings:
        if item.startswith("UNVERIFIED"):
            r.unverified(_short_unverified(item), _unverified_body(item))
            r.detail("  " + item)
        else:
            r.note(item)
    unverified = [w for w in result.warnings if w.startswith("UNVERIFIED")]

    # --- output path ----------------------------------------------------------
    if args.output:
        output_path = Path(args.output)
    else:
        output_path = source_path.with_suffix(".frag")
    companion_path = output_path.with_name(
        output_path.stem + "_audio" + output_path.suffix)
    # The guard must cover an explicit output too: `vs2convert in.fs in.fs`
    # used to overwrite the source and report success.
    targets = [output_path]
    if args.audio:
        targets.append(companion_path)
    if source_path is not None:
        for target in targets:
            if target.resolve() == source_path.resolve():
                _fail(r, name, "refusing to overwrite the input",
                      ["the output path is the input file: %s" % target.name],
                      "pass a different output filename", 4)

    stats = ["%s \u00b7 %d param%s" % (result.format, len(result.params),
                                        "" if len(result.params) == 1 else "s")]
    stats.append("validated")

    # --- render verification --------------------------------------------------
    if args.verify:
        r.step("rendering")
        try:
            from .renderer.pipeline import run_verification
        except ImportError:
            _unavailable(r, name)
        fragments = [("rendered", result.frag, output_path.stem)]
        if args.audio:
            fragments.append(("audio rendered", result.audio_frag,
                              companion_path.stem))
        for label, frag, stem in fragments:
            verification = run_verification(frag, stem)
            if not verification["passed"]:
                errs = verification["errors"]
                if any("unavailable" in e for e in errs):
                    _unavailable(r, name, errs)
                if any("could not create a GL context" in e for e in errs):
                    _unavailable(
                        r, name, errs,
                        "OpenGL is not working on this machine, so the shader "
                        "was not rendered")
                compile_fail = any("compile" in e for e in errs)
                _fail(r, name, "render check failed", _gate_lines(errs),
                      ("the output did not compile; this is a converter "
                       "defect, not a problem with your source"
                       if compile_fail else
                       "it compiled but is not showing anything useful"), 1)
            metrics = verification.get("metrics", {})
            shown = ", ".join(
                "%s %s" % (k, metrics[k])
                for k in ("mean", "std", "alpha", "motion") if k in metrics)
            stats.append("%s (%s)" % (label, shown) if shown else label)

    # --- strict ---------------------------------------------------------------
    if args.strict and unverified:
        _fail(r, name, "UNVERIFIED under --strict",
              ["the conversion rests on an assumption the tool could not check"],
              "check the shader against its original, or drop --strict", 5)

    # --- write ----------------------------------------------------------------
    if args.dry_run:
        r.success(name, wrote="(dry run, nothing written)", stats=stats)
        print(file=r.out)
        print(result.frag)
        return 0

    if not output_path.parent.exists():
        _fail(r, name, "output directory does not exist",
              [str(output_path.parent)], "pass a filename, not a path", 4)
    try:
        output_path.write_text(result.frag, encoding="utf-8")
        if args.audio:
            companion_path.write_text(result.audio_frag, encoding="utf-8")
    except OSError as exc:
        _fail(r, name, "could not write", [str(exc)], None, 4)

    wrote = output_path.name
    if args.audio:
        wrote += " + " + companion_path.name
    r.success(name, wrote=wrote, stats=stats)
    return 0


def _band_range(parser, flag, value, default):
    if value is None:
        return default
    m = _BAND_RANGE_RE.fullmatch(value)
    if not m:
        parser.error("%s wants LO-HI in Hz (e.g. 40-150), got %r"
                     % (flag, value))
    lo, hi = float(m.group(1)), float(m.group(2))
    if lo < 0:
        parser.error("%s: the low frequency must be >= 0" % flag)
    if lo >= hi:
        parser.error("%s: LO must be less than HI" % flag)
    return (lo, hi)


def _react_specs(parser, specs):
    """`--react glow=bass:1,mid:0.5` -> [(knob, bass, mid, high)] or None."""
    seen = {}
    for spec in specs or []:
        if '=' not in spec:
            parser.error("--react wants KNOB=BAND:STRENGTH, got %r" % spec)
        knob, text = spec.split('=', 1)
        knob = knob.strip()
        if not re.fullmatch(r'[A-Za-z_]\w*', knob):
            parser.error("--react: %r is not a knob name" % knob)
        terms = {}
        for part in text.split(','):
            if ':' not in part:
                parser.error("--react: %r wants BAND:STRENGTH, got %r"
                             % (spec, part))
            band, strength = part.split(':', 1)
            band = band.strip().lower()
            if band not in ('bass', 'mid', 'high'):
                parser.error("--react: unknown band %r (bass, mid or high)"
                             % band)
            try:
                terms[band] = float(strength)
            except ValueError:
                parser.error("--react: %r is not a number" % strength)
        seen[knob] = (terms.get('bass', 0.0), terms.get('mid', 0.0),
                      terms.get('high', 0.0))
    return [(k,) + v for k, v in seen.items()] or None


def _check_react_knobs(parser, drives, params):
    """Known-knob check needs the converted manifest, so it runs after it."""
    if not drives:
        return
    names = [p['name'] for p in params]
    for knob, *_ in drives:
        if knob not in names:
            parser.error("--react: unknown knob %r (the manifest has: %s)"
                         % (knob, ', '.join(names) or 'none'))
        if len(names) == 7 and knob == names[4]:
            parser.error("--react: %r is demoted to %s_BASE in the audio file, "
                         "so it cannot be driven" % (knob, knob.upper()))


def _report_decline(r, name, result, source, argv=None):
    """One `stage/gate: reason` line per rejection, then its advice."""
    code = 3 if any(x.stage == "suitability" for x in result.rejections) else 1
    body = []
    for rejection in result.rejections:
        body.extend(_wrap("%s/%s: %s"
                          % (rejection.stage, rejection.gate,
                             rejection.reason)))
        body.extend(_wrap("  " + rejection.detail))
    r.failure(name, "declined", body=body,
              action="fix the source, or convert it by hand", exit_code=code)
    print(file=r.out)
    print("Report this with the source: %s"
          % _issue_url(name, result, source, argv), file=r.out)


def _issue_url(name, result, source, argv=None):
    gates = ", ".join(sorted({x.gate for x in result.rejections}))
    title = "Declined: %s (%s)" % (name, gates)
    command = "vs2convert %s" % (shlex.join(argv) if argv else name)
    lines = ["Command: %s" % command, "", "Rejections:"]
    for rejection in result.rejections:
        lines.append("- %s/%s: %s" % (rejection.stage, rejection.gate,
                                      rejection.reason))
    lines += ["", "Source (truncated):", source[:1500]]
    body = "\n".join(lines)
    return ISSUES_URL + "?" + urlencode({"title": title, "body": body})


def _unavailable(r, name, errs=None, action=None):
    body = [str(e) for e in (errs or ["the render check could not run"])]
    action = action or ("rendering needs moderngl+numpy+Pillow; "
                        "install vs2convert[render]")
    r.skipped(name, "converted, but not verified", body=_wrap(body),
              action=action, exit_code=2)
    sys.exit(2)


def _fail(r, name, headline, body=None, action=None, code=1):
    r.failure(name, headline, body=_wrap(body) if body else None,
              action=action, exit_code=code)
    sys.exit(code)


def _gate_lines(items, width=66):
    """Render gate errors one per line. A GLSL compiler dump arrives as one
    long blob and is unreadable when wrapped, so split it on its own line
    breaks first."""
    out = []
    for it in items:
        text = str(it)
        if "ERROR:" in text or len(text) > 200:
            parts = [p.strip() for p in text.replace("====", "\n").split("\n")]
            for part in parts:
                part = part.replace("ERROR: ", "")
                part = re.sub(r"^(GLSL Compiler failed|fragment_shader|=+)$",
                              "", part)
                part = part.strip()
                if part:
                    out.extend(textwrap.wrap(part, width) or [part])
        else:
            out.extend(textwrap.wrap(text, width) or [text])
    return out


def _wrap(items, width=66):
    """Wrap one message or a list of them to a readable width."""
    if isinstance(items, str):
        items = [items]
    out = []
    for it in items:
        out.extend(textwrap.wrap(str(it), width) or [""])
    return out


def _short_unverified(text):
    """One-line headline for the UNVERIFIED block."""
    if "iChannel" in text:
        return "iChannel assumed to be a plain image"
    return text.split(":")[0][:60].strip()


def _unverified_body(text):
    """Short plain-English consequence. The full text goes to stderr under -v,
    so the default output stays scannable."""
    if "iChannel" in text:
        return ["Shadertoy channels can also be buffers, cubemaps or video,",
                "and only the shader page says which. Check it there, or add a",
                "<name>.stmeta.json beside the .txt. A sound channel declared",
                "as audio reads VS 2's fftTex."]
    return _wrap([text])


if __name__ == "__main__":
    sys.exit(main())

# Tests

```sh
python -m pytest            # whole suite
python -m pytest -q         # same, quieter
sh tests/run_coverage.sh    # statement coverage, CLI subprocesses included
```

The suite is self-contained: it needs only the package and its `dev` extra
(`pip install -e ".[dev]"`). Nothing here walks above this repository, reads a
private corpus, or invokes an external validator.

## What is covered

| file | what it pins |
|---|---|
| `test_api.py` | `convert()` returns a `ConversionResult` for every input, including malformed ones; gates are registered; force/validate flags |
| `test_audio.py` | the measured `hzToX` FFT axis constants and the log/linear axis emitters |
| `test_cli.py` | exit codes, output paths, stdin, `--verify` degradation, verdict shape, ASCII mode |
| `test_collision_renames.py` | user functions colliding with engine variables, GLSL ES 3.00 built-ins (`round`; a VS 2 error), or legacy `noise1`–`noise4` built-ins (a portability hazard) are renamed at definition and call sites; variable redeclaration still declines |
| `test_compile_gate.py` | the emit-time GLSL compile gate declines with the error and line, `--force` cannot bypass it, and a missing compiler produces a visible warning |
| `test_engine.py` | source-shape behaviour: detection, ISF/Shadertoy/GLSLSandbox conversion, aspect, uniforms, feedback |
| `test_gates.py` | every refusal has evidence, an `allows` case, a positive control, and a reachable id |
| `test_pipeline_paths.py` | renderer input selection and output-path handling |
| `test_provenance.py` | ISF `CREDIT`/`LICENSE`/`URL` and metadata `author`/`credit`/`license`/`url` reach manifest `author`/`url` and the provenance comment; no credit leaves `author` empty; GLSLSandbox accepts `--meta` |
| `test_push_guard.py` | `.githooks/pre-push` refuses deletions and non-fast-forward updates, lets a fast-forward through, and is wired in for a real `git push` |
| `test_reference_parity.py` | the 3 curated ISF↔expert pairs and the expert aspect convention |
| `test_scalar_accumulators.py` | scalar accumulator buffer flattening, tiny-buffer gate refinement, template variants, and the declines |
| `test_scope_helpers.py` | comment stripping / code-only scoping helpers |
| `test_shadertoy_meta.py` | sidecar discovery, precedence, and verdict changes from `docs/shadertoy.md` |
| `test_validator.py` | structural validator rules and messages, including rejection of a converter/tool name as manifest `author` |

Fixtures live beside `test_engine.py` (`.shadertoy` / `.fragshadertoy` bodies),
under `tests/fixtures/reference/` (provenance in its README), and under
`tests/fixtures/scalar_accumulators/` (flattening fixtures; provenance in its
README).

## What stayed private, and why

The carve plan (WP6) ported the conversion suite and deliberately dropped
these. They test the private repo's process, not the public package:

| dropped | why |
|---|---|
| `test_safe_edit.py` | repo-editing tooling; `safe_edit.py` remains, used by maintainers |
| `test_claim_linter.py` | conduct/documentation linting over private git history |
| `test_gate_audit.py` | mutation audit that edits source files; it refuses to run standalone by design |
| `test_isf_collections.py`, `test_isf_corpus.py` | oracle over the private shader corpus (`ISF-shaders-main/`, `converted_shaders/`) |
| `test_shader_pipeline.py` | imported `shader-pipeline/`, a private render harness |
| 14 of 17 reference pairs | private corpus material; 3 smallest pairs travel, the rest do not |
| whole-corpus `gl_FragCoord` check | requires the 48-source corpus (incl. gitignored collections) |

Also not ported, for the same reason: `mutants.py`, `run_mutation_tests.py`,
`gate_audit_baseline.txt`, `run_gate_audit.sh`, `claim_linter*`,
`corpus_scan.py`, `run_coverage.sh`, `coverage_breakdown.py`, `hand_flattened/`
and the `real_shadertoy_*` fixtures.

If you need corpus-level coverage, run it in the private repo where the oracle
and the collections exist. This suite stays green without them.

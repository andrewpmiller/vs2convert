# Contributing

Contributions are accepted under the MIT license (see `LICENSE`). There is no
CLA — you keep your copyright, and the project gets the same permissive terms
everyone else has.

## Developer Certificate of Origin (DCO)

Every commit must be signed off. Sign-off is a one-line statement that you
wrote the patch, or have the right to submit it under the project license:

```
git commit -s -m "your message"
```

That appends:

```
Signed-off-by: Your Name <you@example.com>
```

Use your real name and a reachable address. Commits without a sign-off are
not merged; `git rebase --signoff` fixes a branch retroactively.

## Development

The package supports Python >= 3.10, and is developed and tested on 3.14.

```
/opt/homebrew/bin/python3.14 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

Rendering verification additionally needs the `render` extra:
`.venv/bin/pip install -e ".[dev,render]"`.

## Git hooks

`core.hooksPath` is local to a clone, so enable it once per clone:

```
git config core.hooksPath .githooks
```

`.githooks/pre-push` refuses a ref deletion (branch or tag) and any update that is
not a fast-forward, including a forced branch push and a tag overwrite; it names
the refspec. Re-run with `ALLOW_DESTRUCTIVE=1` when the operation is intended.
`git push --no-verify` bypasses it, and so does any push from another clone that
has not run the command above.

## Tests

`pytest` must be green. New conversion behaviour needs a test; a refusal gate
needs a positive control showing what the same gate still allows.

## Reporting conversion bugs

Include the source shader (or the smallest version that reproduces the
problem), the exact command, and the full output. A conversion that is wrong
but does not decline is more valuable to report than one that declines.

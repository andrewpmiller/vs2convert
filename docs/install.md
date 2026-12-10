# Install vs2convert

*Part of the [vs2convert](../README.md) documentation.*

Pick the uv or pipx route and you get a permanent `vs2convert` command
on your `PATH`. The rest covers one-off runs, existing pip setups, and
virtual environments. Try the routes in this order.

## uv (recommended)

uv puts one permanent `vs2convert` command on your `PATH`:

```sh
uv tool install vs2convert
vs2convert my-shader.fs
```

uv looks after Python and the dependencies for you. It downloads and
manages its own Python, builds the isolated environment, and installs
what `vs2convert` needs into it. `vs2convert` requires Python 3.10 or
newer (`requires-python >= 3.10`). The Python uv brings meets that
floor. You install neither Python nor dependencies by hand.

If you do not have uv yet, install it with the installer for your
system. On macOS and Linux:

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
```

On Windows, in PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Or, if you already have Homebrew:

```sh
brew install uv
```

`uv tool install` puts the `vs2convert` command in the uv tool bin
directory, usually `~/.local/bin` unless you have configured it
otherwise. Check yours with `uv tool dir --bin`. If the shell cannot
find `vs2convert`,
run `uv tool update-shell` to add that directory to your `PATH`, then
open a new terminal.

## pipx

`pipx` puts one isolated command on your `PATH`, with nothing to maintain:
no virtual environment to create yourself, and no packages landing in your
system Python. Two steps, once `pipx` itself is on your machine:

```sh
pipx install vs2convert
vs2convert my-shader.fs
```

pipx needs a recent Python to build that isolated environment.
`vs2convert` requires Python 3.10 or newer (`requires-python >= 3.10`).
That floor surprises people. A stock Mac ships `/usr/bin/python3` at
3.9.6. That version sits below the floor. A fresh Windows install ships
no Python at all. This page offers no "use your system Python" route.
If the only Python you have sits below the floor, use the uv route
above instead. uv looks after Python and the dependencies for you, so
the floor stops mattering there.

If your shell cannot find `vs2convert` after installing, run
`pipx ensurepath` to put the directory pipx installs commands into on
your `PATH`, then open a new terminal.

## Run once without installing

```sh
uvx vs2convert my-shader.fs
```

This runs the current release in a throwaway environment. It leaves
nothing on your `PATH`. It is the quick one-off route. It is not an
install. Every run repeats it. Keep the persistent routes above.

## pip, and the developer venv route

If you already have pip on a Python that meets the floor above, plain pip
works too:

```sh
pip install vs2convert
```

Last is the developer route, for people who already work inside
virtual environments and want the tool inside one. Make the
environment with a Python that meets the floor above:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install vs2convert
.venv/bin/vs2convert my-shader.fs
```

On Windows the venv commands live in `.venv\Scripts\` instead of
`.venv/bin\`.

## Render verification

Converting needs no GPU. Checking a conversion with `--verify` needs a
GPU. It needs `moderngl`, NumPy and Pillow. It needs a working GL driver
on the machine.

What you gain from it: `--verify` renders the converted shader headlessly
before you open VS 2. It prints luminance mean, spread, alpha and motion
on the success line. It fails the run on an empty, flat or dark result.
It also fails on a frozen result from a shader whose manifest declares
movement. That is machine evidence the file compiles and draws, instead
of finding out by eye in VS 2. See [`--verify`](cli.md#--verify) for the
flag itself.

Add the `render` extra to whichever install you chose:

```sh
uv tool install "vs2convert[render]"                    # uv
pipx install "vs2convert[render]"                       # pipx
uvx --from 'vs2convert[render]' vs2convert my-shader.fs --verify
pip install "vs2convert[render]"                        # pip
```

There is one exception. If you already installed the plain `vs2convert`
with pipx, `pipx install "vs2convert[render]"` leaves that install as it
is. Reinstall with the extra instead:

```sh
pipx install --force "vs2convert[render]"
```

Without the extra, conversion still works. The converted file is the
same either way. Only `--verify` stops. You lose the render check. VS 2
is where you find out whether the result draws properly. It
exits with code 2. It reports "render verification unavailable". The
render stack is missing on this machine. The shader did not fail to
convert.

## Upgrade and uninstall

One line each, for the two persistent routes:

```sh
uv tool upgrade vs2convert
uv tool uninstall vs2convert
pipx upgrade vs2convert
pipx uninstall vs2convert
```

## From a checkout

Contributors install from a clone instead of from a release. This page
is for users; the checkout steps live in
[CONTRIBUTING.md](../CONTRIBUTING.md).

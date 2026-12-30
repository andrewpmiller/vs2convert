# Scalar accumulator buffer fixtures

Real ISF sources from the bareimage/dot2dot collection (`bareimage-ISF/ISF/`),
CC BY-NC-SA, kept as conversion fixtures for ticket 05.

| file | origin / purpose |
|---|---|
| `IM-GLowHeart.fs` | `Release.2/IM-GLowHeart.fs` - time-plus-parameter variant (tiny `timeBuffer` and `paramBuffer`). |
| `IM-SWIRL-SmoothTransition.fs` | `Release.1/IM-SWIRL-SmoothTransition.fs` - rotation-buffer variant (`rotationBuffer` eases `rotationDirection`). |
| `IM-SnowShade1.fs` | `Release.4/IM-SnowShade1.fs` - tiny buffers named `bufferA` / `bufferB`, like Shadertoy feedback buffers. |
| `IM-Flowers.fs` | `Release.2/IM-Flowers.fs` - true feedback (persistent full-resolution `feedbackBuffer`); must keep declining. |
| `negative-unclassifiable.fs` | Hand-stripped from `IM-GLowHeart.fs`: the `paramBuffer` channel `r` writes a geometric decay (`prev * 0.9 + 0.1`) instead of easing/integration, while the `timeBuffer` pass remains classifiable. The whole conversion must decline. |

The fixtures are test data only, not shipped shader content.

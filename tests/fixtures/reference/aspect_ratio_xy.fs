/*{
  "DESCRIPTION": "Aspect corrected as RENDERSIZE.x / RENDERSIZE.y (0.1.3 spelling)",
  "CATEGORIES": ["Test"],
  "INPUTS": [
    {"NAME": "level", "TYPE": "float", "DEFAULT": 0.5, "MIN": 0.0, "MAX": 1.0}
  ]
}*/

void main() {
    vec2 p = isf_FragNormCoord * 2.0 - 1.0;
    p.x *= RENDERSIZE.x / RENDERSIZE.y;
    gl_FragColor = vec4(p * level, 0.0, 1.0);
}

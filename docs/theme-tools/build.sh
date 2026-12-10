#!/bin/sh
# build.sh <name> "<comment>" <bg r,g,b floats> : joins the header, BG, the shared part and the body into <name>.glsl
cd "$(dirname "$0")"
{ printf '%s\n' "$2"; printf 'const vec3 BG = vec3(%s);\n' "$3"; cat common.glsl "$1.body.glsl"; } > "$1.glsl"

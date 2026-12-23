//!HOOK MAIN
//!BIND HOOKED
//!DESC KM mirror
vec4 hook() { vec2 p = HOOKED_pos; p.x = 1.0-p.x; return HOOKED_tex(p); }

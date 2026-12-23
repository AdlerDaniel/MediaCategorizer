//!HOOK MAIN
//!BIND HOOKED
//!DESC KM preview 720p
//!WHEN MAIN.w MAIN.h > MAIN.w 1280 > *
//!WIDTH 1280
//!HEIGHT MAIN.h 1280 * MAIN.w /
vec4 hook() {
    vec2 d = HOOKED_pt * 0.5;
    return 0.25 * (HOOKED_tex(HOOKED_pos + d) + HOOKED_tex(HOOKED_pos - d)
                 + HOOKED_tex(HOOKED_pos + vec2(d.x,-d.y)) + HOOKED_tex(HOOKED_pos + vec2(-d.x,d.y)));
}

//!HOOK MAIN
//!BIND HOOKED
//!DESC KM preview 720p
//!WHEN MAIN.h MAIN.w > MAIN.h 1280 > *
//!WIDTH MAIN.w 1280 * MAIN.h /
//!HEIGHT 1280
vec4 hook() {
    vec2 d = HOOKED_pt * 0.5;
    return 0.25 * (HOOKED_tex(HOOKED_pos + d) + HOOKED_tex(HOOKED_pos - d)
                 + HOOKED_tex(HOOKED_pos + vec2(d.x,-d.y)) + HOOKED_tex(HOOKED_pos + vec2(-d.x,d.y)));
}

//!HOOK MAIN
//!BIND HOOKED
//!DESC KM preview 720p
//!WHEN MAIN.w MAIN.h > MAIN.h 720 > *
//!WIDTH MAIN.w 720 * MAIN.h /
//!HEIGHT 720
vec4 hook() {
    vec2 d = HOOKED_pt * 0.5;
    return 0.25 * (HOOKED_tex(HOOKED_pos + d) + HOOKED_tex(HOOKED_pos - d)
                 + HOOKED_tex(HOOKED_pos + vec2(d.x,-d.y)) + HOOKED_tex(HOOKED_pos + vec2(-d.x,d.y)));
}

//!HOOK MAIN
//!BIND HOOKED
//!DESC KM preview 720p
//!WHEN MAIN.w MAIN.h > ! MAIN.w 720 > *
//!WIDTH 720
//!HEIGHT MAIN.h 720 * MAIN.w /
vec4 hook() {
    vec2 d = HOOKED_pt * 0.5;
    return 0.25 * (HOOKED_tex(HOOKED_pos + d) + HOOKED_tex(HOOKED_pos - d)
                 + HOOKED_tex(HOOKED_pos + vec2(d.x,-d.y)) + HOOKED_tex(HOOKED_pos + vec2(-d.x,d.y)));
}


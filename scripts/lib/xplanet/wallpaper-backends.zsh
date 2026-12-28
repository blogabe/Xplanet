# The renderer and helper are one package, not independent PATH lookups.
# REPLY is the helper path on success or a diagnosis on failure.
resolve_desktop_layer_helper() {
    local renderer="${1:A}" helper
    desktop_renderer_report=''
    [[ "$renderer" == /* && "$renderer" != *[[:cntrl:]]* && -f "$renderer" && -x "$renderer" ]] || {
        REPLY="The fileless desktop requires a valid Xplanet executable"
        return 1
    }
    if ! desktop_renderer_report=$(LC_ALL=C "$renderer" -version 2>/dev/null) || ! desktop_report_has_frame_pipe; then
        REPLY="The fileless desktop requires a renderer that advertises 'Frame pipe: 1'; install or update the compatible Xplanet package"
        return 1
    fi
    helper="${renderer:h}/xplanet-desktop"
    [[ -f "$helper" && -x "$helper" && ! -L "$helper" && "$helper" != "$renderer" ]] || {
        REPLY="The fileless desktop requires the packaged xplanet-desktop executable beside the renderer"
        return 1
    }
    REPLY="$helper"
}

# Ask only the helper shipped beside the already resolved renderer, and
# only on an explicit opt-in.
desktop_helper_capabilities() {
    LC_ALL=C "$1" --capabilities 2>/dev/null
}

desktop_helper_supports() {
    [[ $'\n'$1$'\n' == *$'\n'"$2"$'\n'* ]]
}

desktop_report_has_frame_pipe() {
    [[ $'\n'${desktop_renderer_report:-}$'\n' == *$'\nFrame pipe: 1\n'* ]]
}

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
# only on an explicit opt-in. The legacy helper does not implement this.
desktop_helper_capabilities() {
    LC_ALL=C "$1" --capabilities 2>/dev/null
}

desktop_helper_supports() {
    [[ $'\n'$1$'\n' == *$'\n'"$2"$'\n'* ]]
}

desktop_report_has_frame_pipe() {
    [[ $'\n'${desktop_renderer_report:-}$'\n' == *$'\nFrame pipe: 1\n'* ]]
}

desktop_codec_report() {
    [[ $'\n'${desktop_renderer_report:-}$'\n' == *$'\nCompiled with support for:\n'* ]]
}

desktop_report_has_codec() {
    [[ $'\n'${desktop_renderer_report:-}$'\n' == *$'\n\t'"$1"$'\n'* ]]
}

desktop_needs_map_codec_check() {
    desktop_codec_report &&
        { ! desktop_report_has_codec JPEG || ! desktop_report_has_codec GIF || ! desktop_report_has_codec TIFF; }
}

# Follow the renderer's resolved paths, token parsing, and active night-map
# rules. Read only a failed path's signature, not its extension: Xplanet
# decides the format from the file bytes. No image or desktop state is written.
desktop_map_codec_check() {
    local executable=$1 working=$2; shift 2
    local argument body=earth body_next=false report count index field file header codec
    for argument in "$@"; do
        if [[ "$body_next" == true ]]; then
            body=${argument:l} body_next=false
            continue
        fi
        case "$argument" in
            -body|-target) body_next=true ;;
            -body=*|-target=*) body=${argument#*=}; body=${body:l} ;;
        esac
    done
    # Native validation also checks resources such as marker tables. Missing
    # optional data is not a codec failure and may be filled by a later refresh.
    report=$(cd -- "$working" && LC_ALL=C "$executable" -validate "$@" 2>/dev/null)
    [[ -n "$report" ]] ||
        { REPLY="Could not check map formats with the installed Xplanet renderer"; return 1; }
    count=$(print -r -- "$report" | /usr/bin/plutil -extract diagnostics raw -expect array -o - - 2>/dev/null) ||
        { REPLY="The installed Xplanet renderer did not return scene validation diagnostics"; return 1; }
    for ((index = 0; index < count; ++index)); do
        [[ "$(print -r -- "$report" | /usr/bin/plutil -extract "diagnostics.$index.code" raw -o - - 2>/dev/null)" == invalid_image ]] || continue
        field=$(print -r -- "$report" | /usr/bin/plutil -extract "diagnostics.$index.field" raw -o - - 2>/dev/null) || continue
        case "$field" in
            "$body".map|"$body".night_map|"$body".bump_map|"$body".cloud_map|"$body".specular_map|-background) ;;
            *) continue ;;
        esac
        file=$(print -r -- "$report" | /usr/bin/plutil -extract "diagnostics.$index.path" raw -o - - 2>/dev/null) || continue
        [[ "$file" != *[[:cntrl:]]* ]] || continue
        [[ "$file" == /* ]] || file="$working/$file"
        [[ -f "$file" && -r "$file" ]] || continue
        header=$(/usr/bin/od -An -N4 -tx1 "$file" 2>/dev/null) || continue
        header=${header//[[:space:]]/}
        case "$header" in
            ffd8????) codec=JPEG ;;
            47494638) codec=GIF ;;
            49492a00|4d4d002a) codec=TIFF ;;
            *) continue ;;
        esac
        desktop_report_has_codec "$codec" && continue
        REPLY="The installed renderer lacks $codec support required by $field (${file:t}). Choose a renderer with $codec or configure compatible image assets"
        return 1
    done
    return 0
}

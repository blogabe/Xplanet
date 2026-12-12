# Explicit support inspection only. Never sourced by start/restart.
renderer_diagnostics() (
    local renderer='' path_choice='' show=false verbose=false save=false explicit=false
    local python_bin mode='' selection=path
    local -a desktop_args options
    if [[ "${1:-}" == --help || "${1:-}" == -h ]]; then
        (( $# == 1 )) || fail "diagnostics --help takes no other arguments"
        print -- 'Usage: scripts/xplanet.sh diagnostics [--renderer /absolute/path/to/xplanet2] [--verbose] [--save | --show]'
        print -- 'Check the next-start renderer and scene without changing them. --save records version evidence; --show only reads it.'
        print -- 'No renderer or Python is invoked by this help. See docs/configurator/diagnostics.md.'
        return 0
    fi
    while (( $# )); do
        case "$1" in
            --renderer)
                (( $# >= 2 )) || fail "--renderer needs an absolute executable path"
                [[ "$2" == /* ]] || fail "diagnostic renderer must be an absolute executable path"
                renderer=$2 explicit=true selection=explicit
                shift 2 ;;
            --show) show=true; shift ;;
            --verbose) verbose=true; shift ;;
            --save) save=true; shift ;;
            *) fail "unknown diagnostics option: $1; use diagnostics --help" ;;
        esac
    done
    [[ "$show" != true || "$save" != true ]] || fail "--show and --save are mutually exclusive"
    # Reading saved evidence must not run the policy reader or renderer.
    if [[ "$show" == false ]]; then
        if [[ "$explicit" == false ]]; then
            load_helpers display
            if v2_desktop_requested ||
               [[ -e "$project_root/config/xp.def" || -L "$project_root/config/xp.def" ||
                  -e "$project_root/config/desktop.scene" || -L "$project_root/config/desktop.scene" ||
                  -e "$project_root/config/desktop-v2.scene" || -L "$project_root/config/desktop-v2.scene" ]]; then
                desktop_command
                renderer=$XPLANET_BIN selection=configured
                if [[ -n "$V2_REACTIVE" ]]; then
                    mode=reactive
                elif [[ -n "$V2_SCENE" ]]; then
                    mode=authored
                    options+=(--scene "$V2_SCENE" --scene-root "$V2_SCENE_ROOT")
                else
                    mode=legacy
                fi
                options+=(--mode "$mode" --transport "$XPLANET_DESKTOP_TRANSPORT")
                if [[ -n "$V2_FIT" ]]; then options+=(--fit); fi
                if [[ -n "$V2_PLACEMENT" ]]; then options+=(--placement); fi
            fi
        fi
        if [[ "$mode" == legacy || "${renderer:t}" == xplanet ]]; then
            path_choice=$(whence -p xplanet) || path_choice=''
            [[ -n "$path_choice" ]] || path_choice=$(whence -p xplanet2) || path_choice=''
        else
            path_choice=$(whence -p xplanet2) || path_choice=''
            [[ -n "$path_choice" ]] || path_choice=$(whence -p xplanet) || path_choice=''
        fi
        [[ -n "$renderer" ]] || renderer="$path_choice"
        [[ -n "$renderer" ]] || fail "no renderer on PATH; use diagnostics --renderer /absolute/path/to/xplanet2"
        [[ -z "$path_choice" ]] || options+=(--path-choice "${path_choice:a}")
    fi
    [[ -z "$renderer" ]] || options+=(--renderer "${renderer:a}")
    [[ "$show" != true ]] || options+=(--show)
    [[ "$verbose" != true ]] || options+=(--verbose)
    [[ "$save" != true ]] || options+=(--save)
    python_bin=$("$script_dir/run-totalmarker" --python-path) || return $?
    PYTHONPATH="$script_dir" PYTHONDONTWRITEBYTECODE=1 "$python_bin" -P -s -B -m configurator.binary_diagnostics \
        --root "$project_root" --selection "$selection" "${options[@]}"
)

#!/bin/zsh
emulate -R zsh
set -u
umask 077

script_dir=$(CDPATH= cd -- "$(dirname -- "${0:A}")" && pwd -P)
project_root=$(CDPATH= cd -- "$script_dir/.." && pwd -P)

# Help must return before definitions, prerequisites or preparation are inspected.
if [[ "${1:-}" == --help || "${1:-}" == -h ]]; then
    (( $# == 1 )) || { print -u2 -- 'xp-setup.sh: --help takes no other arguments'; exit 2; }
    cat <<'USAGE'
Usage: scripts/xplanet.sh setup [--help | --dry-run | --check | --defaults]
       scripts/xplanet.sh setup --check-handoff DIRECTORY

With no option, prompt before preparing files, live data refresh and optional
launchd registration. Xplanet and Python 3.11+ must already be available.
Setup installs no packages or virtual environment. Existing personal settings
are retained unless you approve a proposed change.
Existing launchd registrations are left alone; registration may start Xplanet.
Interactive setup also offers to copy optional zsh tab completion into an
existing directory you choose from your shell's fpath. It never edits dotfiles.

  --help, -h          Show help before configuration/prerequisite inspection
  --dry-run          Describe directory/file/link preparation without writing
  --check            Check that preparation; 0 ready, 1 preparation needed
  --defaults         Prepare missing files without prompts or live actions.
                     No refresh, job registration, desktop start or completion.
  --check-handoff DIR Verify a scene review bundle without preparation or jobs

Preparation checks do not establish provider access or live launchd readiness.
Apply-mode exit codes: 0 completed, 1 failed core steps, 2 invalid/unsafe input
or ended input, 3 cancelled/stopped. Cancellation after preparation retains it.
Scene selection and desktop restart are separate explicit operations.
USAGE
    exit 0
fi

# Read-only handoff verification returns before any legacy definition or setup work.
if [[ "${1:-}" == --check-handoff ]]; then
    (( $# == 2 )) || { print -u2 -- 'xp-setup.sh: --check-handoff requires one directory'; exit 2; }
    exec "$script_dir/run-configurator" --check-handoff "$2"
fi

# Launchd plan: inspect every job first, render only missing personal plists
# with plutil, then link missing LaunchAgents. Existing files are never replaced.
# The internal mode lets isolated tests exercise this without running setup.
prepare_launchd_files() (
    temporary=''
    trap '[[ -z "$temporary" ]] || rm -f -- "$temporary"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP

    fail() {
        if [[ "${optional_job_review:-false}" == true ]]; then
            print -u2 -- "Optional LaunchAgent needs review: $1"
        else
            print -u2 -- "Launchd preparation refused: $1"
        fi
        exit 2
    }
    entry_exists() { [[ -e "$1" || -L "$1" ]]; }
    real_dir() { [[ -d "$1" && ! -L "$1" ]] || fail "$1 must be a real directory"; }
    regular() { [[ -f "$1" && ! -L "$1" ]] || fail "$1 must be a real regular file"; }
    plist_get() { /usr/bin/plutil -extract "$2" raw -o - -- "$1" 2>/dev/null; }
    plist_type() { /usr/bin/plutil -type "$2" -- "$1" 2>/dev/null; }
    plist_has() { plist_type "$1" "$2" >/dev/null; }
    plist_set() { /usr/bin/plutil -replace "$2" -string "$3" -- "$1" >/dev/null || fail "Cannot render $1"; }

    (( $# >= 2 && $# <= 9 )) || fail "expected --home PATH and optional job flags"
    [[ "$1" == --home ]] || fail "expected --home PATH"
    home="$2"
    shift 2
    local include_clouds=false include_volcano=true include_aurora=false
    local include_norad=false include_eclipse=false stock_only=false skip_monthly=false
    for flag in "$@"; do
        case "$flag" in
            --stock-only) stock_only=true ;;
            --skip-monthly) skip_monthly=true ;;
            --include-clouds) include_clouds=true ;;
            --exclude-volcano) include_volcano=false ;;
            --include-aurora) include_aurora=true ;;
            --include-norad) include_norad=true ;;
            --include-eclipse) include_eclipse=true ;;
            *) fail "unknown option: $flag" ;;
        esac
    done
    [[ "$home" == /* && "$home" == "${home:A}" ]] ||
        fail "HOME must be an absolute directory without symlink ancestors"
    real_dir "$home"
    real_dir "$project_root/scripts"
    real_dir "$project_root/scripts/launchd"
    real_dir "$project_root/logs"
    real_dir "$project_root/images"
    regular "$project_root/scripts/xplanet.sh"
    [[ -x "$project_root/scripts/xplanet.sh" ]] || fail "The Xplanet launcher must be executable"
    [[ -x /usr/bin/plutil ]] || fail "macOS plutil is unavailable"

    # Keep inherited personal settings intact; tell the operator exactly what
    # to fix instead of silently guessing a replacement path.
    path_failure() {
        local file="$1" key="$2" value="$3" resolved="$4" expected="$5"
        print -ru2 -- "Launchd path in $file:"
        print -ru2 -- "  $key: $value"
        print -ru2 -- "  resolved: $resolved"
        print -ru2 -- "  expected: $expected"
        print -ru2 -- 'Relative paths are resolved from WorkingDirectory; ./Users/... is not /Users/... .'
        fail "Review local launchd $key: $file"
    }

    verify_log() {
        local value="$1" working="$2" file="${3:-}" key="${4:-log path}" path resolved
        path="$value"
        [[ "$path" == /* ]] || path="$working/$path"
        resolved="${path:A}"
        [[ "${resolved:h}" == "$project_root/logs" ]] ||
            path_failure "$file" "$key (log path)" "$value" "$resolved" "a log path under $project_root/logs"
        if entry_exists "$path"; then
            regular "$path"
        fi
    }

    # The same structure is checked before preserving a personal plist and
    # after rendering a new one. Examples expose installation-root placeholders;
    # personal jobs may use absolute or WorkingDirectory-relative paths in this root.
    verify_plist() {
        local path="$1" job="$2" command="$3" working="$4" kind="$5"
        local key value launcher
        regular "$path"
        /usr/bin/plutil -lint -- "$path" >/dev/null || fail "Invalid launchd plist: $path"
        [[ "$(plist_get "$path" Label)" == "local.xplanet.$job" &&
           "$(plist_type "$path" ProgramArguments)" == array &&
           "$(plist_get "$path" ProgramArguments)" == 2 &&
           "$(plist_get "$path" ProgramArguments.1)" == "$command" ]] || {
            [[ "$kind" == example ]] && fail "Unexpected launchd example structure: $path"
            fail "Review local launchd ProgramArguments or Label: $path"
        }
        if plist_has "$path" Program; then
            [[ "$kind" == example ]] && fail "Unexpected Program override in example: $path"
            fail "Review local launchd Program override: $path"
        fi
        if [[ "$kind" == example ]]; then
            value=__XPLANET_ROOT__
            [[ "$job" == earth-map ]] && value+=/images
            [[ "$(plist_get "$path" WorkingDirectory)" == "$value" &&
               "$(plist_get "$path" ProgramArguments.0)" == __XPLANET_ROOT__/scripts/xplanet.sh ]] ||
                fail "Unexpected installation-root placeholders: $path"
        fi
        if [[ "$kind" == local ]]; then
            value=$(plist_get "$path" WorkingDirectory)
            [[ "$value" == /* && "${value:A}" == "$working" ]] ||
                path_failure "$path" WorkingDirectory "$value" "${value:A}" "$working"
            value=$(plist_get "$path" ProgramArguments.0)
            [[ "$value" == /* || "$value" == */* ]] ||
                fail "Review local launchd ProgramArguments.0: $path"
            launcher="$value"
            [[ "$launcher" == /* ]] || launcher="$working/$launcher"
            [[ "${launcher:A}" == "$project_root/scripts/xplanet.sh" ]] ||
                path_failure "$path" ProgramArguments.0 "$value" "${launcher:A}" "$project_root/scripts/xplanet.sh"
        fi
        for key in StandardOutPath StandardErrorPath; do
            [[ "$(plist_type "$path" "$key")" == string ]] ||
                fail "Review launchd $key in $path"
            value=$(plist_get "$path" "$key")
            if [[ "$kind" == example ]]; then
                [[ "$value" == __XPLANET_ROOT__/logs/* ]] || fail "Unexpected $key in $path"
                value="$project_root/${value#__XPLANET_ROOT__/}"
            fi
            verify_log "$value" "$working" "$path" "$key"
        done
        if plist_has "$path" EnvironmentVariables; then
            [[ "$(plist_type "$path" EnvironmentVariables)" == dictionary ]] ||
                fail "Review launchd EnvironmentVariables in $path"
        fi
        if [[ "$kind" == local ]] && plist_has "$path" EnvironmentVariables.TOTALMARKER_PYTHON; then
            # An explicit override may differ from the interactive interpreter.
            [[ "$(plist_type "$path" EnvironmentVariables.TOTALMARKER_PYTHON)" == string ]] ||
                fail "Review local launchd TOTALMARKER_PYTHON: $path"
            value=$(plist_get "$path" EnvironmentVariables.TOTALMARKER_PYTHON)
            [[ "$value" == /* && -x "$value" ]] &&
                "$value" -B -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
                    >/dev/null 2>&1 ||
                fail "Review local launchd TOTALMARKER_PYTHON: $path"
        fi
    }

    job_paths() {
        job="$1"
        command="$job"
        working="$project_root"
        if [[ "$job" == earth-map ]]; then
            command=earth
            working="$project_root/images"
        fi
        local name="local.xplanet.$job.plist"
        example="$project_root/scripts/launchd/$name.example"
        local_plist="$project_root/scripts/launchd/$name"
        agent="$agents/$name"
    }

    render_local_plist() {
        local key value resolved
        temporary=$(mktemp "$project_root/scripts/launchd/.local.xplanet.$job.XXXXXX") ||
            fail "Stopped at $local_plist"
        cat -- "$example" > "$temporary" || fail "Stopped at $local_plist"
        plist_set "$temporary" WorkingDirectory "$working"
        # plutil -replace on an array index inserts instead of replacing it.
        /usr/bin/plutil -remove ProgramArguments.0 -- "$temporary" >/dev/null || fail "Stopped at $local_plist"
        /usr/bin/plutil -insert ProgramArguments.0 -string "$project_root/scripts/xplanet.sh" -- "$temporary" >/dev/null ||
            fail "Stopped at $local_plist"
        for key in StandardOutPath StandardErrorPath; do
            value=$(plist_get "$example" "$key")
            resolved="$project_root/${value#__XPLANET_ROOT__/}"
            resolved="${resolved:A}"
            verify_log "$resolved" "$working" "$temporary" "$key"
            plist_set "$temporary" "$key" "$resolved"
        done
        verify_plist "$temporary" "$job" "$command" "$working" local
        (setopt noclobber; cat -- "$temporary" > "$local_plist") || fail "Stopped at $local_plist"
        rm -- "$temporary"
        temporary=''
        (( prepared += 1 ))
    }

    jobs=(start)
    if [[ "$stock_only" == false ]]; then
        [[ "$skip_monthly" == true ]] || jobs+=(earth-map)
        jobs+=(quake storm)
        [[ "$include_volcano" == false ]] || jobs+=(volcano)
        [[ "$include_clouds" == false ]] || jobs+=(clouds)
        [[ "$include_aurora" == false ]] || jobs+=(aurora)
        [[ "$include_norad" == false ]] || jobs+=(norad)
        [[ "$include_eclipse" == false ]] || jobs+=(eclipse)
    fi
    agents="$home/Library/LaunchAgents"
    for directory in "$home/Library" "$agents"; do
        if entry_exists "$directory"; then real_dir "$directory"; fi
    done

    verify_optional_plist() (
        local optional_job_review=true
        verify_plist "$@"
    )

    local -a copied_optional skipped_optional
    copied_optional=()
    skipped_optional=()
    skip_optional_agent() {
        skipped_optional+=("$job")
        print -ru2 -- "Skipping $job automation: review $1. It was left unchanged."
        print -- "XPLANET_SETUP_SKIPPED $job"
    }

    # Inspect the entire batch before writing. NORAD and eclipse previously
    # documented manual installation, including a standalone copy in LaunchAgents.
    for job in "${jobs[@]}"; do
        job_paths "$job"
        verify_plist "$example" "$job" "$command" "$working" example
        if [[ "$job" == norad || "$job" == eclipse ]] && entry_exists "$agent"; then
            if [[ -f "$agent" && ! -L "$agent" ]] &&
               verify_optional_plist "$agent" "$job" "$command" "$working" local; then
                copied_optional+=("$job")
                print -- "Keeping existing copied LaunchAgent: $agent"
                continue
            elif [[ ! -L "$agent" || "$(readlink "$agent")" != "$local_plist" ]]; then
                skip_optional_agent "the existing LaunchAgent at $agent"
                continue
            fi
        fi
        if entry_exists "$local_plist"; then
            if [[ "$job" == norad || "$job" == eclipse ]]; then
                if ! verify_optional_plist "$local_plist" "$job" "$command" "$working" local; then
                    skip_optional_agent "the existing job definition at $local_plist"
                    continue
                fi
            else
                verify_plist "$local_plist" "$job" "$command" "$working" local
            fi
        fi
        if entry_exists "$agent"; then
            [[ -L "$agent" && "$(readlink "$agent")" == "$local_plist" ]] ||
                fail "Existing LaunchAgent needs review: $agent"
        fi
    done

    # Write only after the complete preflight has passed.
    if ! entry_exists "$home/Library"; then mkdir -- "$home/Library" || fail "Stopped at $home/Library"; fi
    if ! entry_exists "$agents"; then mkdir -- "$agents" || fail "Stopped at $agents"; fi
    real_dir "$home/Library"
    real_dir "$agents"
    prepared=0
    for job in "${jobs[@]}"; do
        job_paths "$job"
        if (( ${skipped_optional[(Ie)$job]} )); then
            continue
        elif (( ${copied_optional[(Ie)$job]} )); then
            verify_plist "$agent" "$job" "$command" "$working" local
            continue
        fi
        if ! entry_exists "$local_plist"; then
            render_local_plist
        fi
        verify_plist "$local_plist" "$job" "$command" "$working" local
        real_dir "$agents"
        if ! entry_exists "$agent"; then
            ln -s -- "$local_plist" "$agent" || fail "Stopped at $agent"
            (( prepared += 1 ))
        elif [[ ! -L "$agent" || "$(readlink "$agent")" != "$local_plist" ]]; then
            fail "Existing LaunchAgent needs review: $agent"
        fi
    done
    print -- "Launchd files ready; $prepared new entries prepared"
)

if [[ "${1:-}" == --prepare-launchd ]]; then
    shift
    prepare_launchd_files "$@"
    exit $?
fi

fail() {
    print -u2 -- "xp-setup.sh: $1"
    exit 2
}

ask() {
    local answer
    read -r "answer?$1 [y/N] " || fail "input ended before setup was confirmed"
    [[ "$answer" == [Yy] ]]
}

if (( $# > 1 )); then
    fail "expected --dry-run, --check, --defaults or no option"
fi
case "${1:-}" in
    --dry-run|--check|--defaults|'') ;;
    *) fail "expected --dry-run, --check, --defaults or no option" ;;
esac
setup_mode=${1:-apply}
setup_defaults=false
if [[ "$setup_mode" == --defaults ]]; then
    setup_defaults=true
    setup_mode=apply
fi

entry_exists() { [[ -e "$1" || -L "$1" ]]; }
real_dir() {
    local current="$project_root" part
    for part in ${(s:/:)1}; do
        current="$current/$part"
        [[ -d "$current" && ! -L "$current" ]] || fail "$current must be a real directory"
    done
}
verify_target() {
    local name="$1" target="$2" candidate="$project_root/${1:h}/$2"
    [[ "$target" != /* ]] || fail "$name points outside the project"
    local resolved="${candidate:a}"
    [[ "$resolved" == "$project_root/"* ]] || fail "$name points outside the project"
    local relative="${resolved#$project_root/}"
    if [[ "$name" == images/solarsystem ]]; then
        [[ "$relative" == maps/solarsystem || "$relative" == config/images/solarsystem ]] ||
            fail "$name must point to retained solar-system imagery"
        real_dir "$relative"
    elif [[ "$name" == markers/earth ]]; then
        [[ "$relative" == config/earth ]] || fail "$name must point to config/earth"
        real_dir config
        if ! entry_exists "$resolved"; then
            [[ -f "$project_root/config/earth.example" && ! -L "$project_root/config/earth.example" ]] ||
                fail "config/earth.example must be a real regular file"
        else
            [[ -f "$resolved" && ! -L "$resolved" ]] || fail "$name has an invalid target"
        fi
    else
        [[ "$relative" == maps/* ]] || fail "$name must point to an internal map asset"
        real_dir "${relative:h}"
        [[ -f "$resolved" && ! -L "$resolved" ]] || fail "$name has an invalid target"
    fi
}


# Only exact links previously produced by setup are eligible for relocation.
managed_map_replacement() {
    local name="$1" previous="$2" proposed="$3" month
    REPLY=''
    if [[ "$name" == images/earth.png ]]; then
        for month in {01..12}; do
            if [[ "$previous" == "../assets/maps/$map_folder/$map_name.2004${month}.3x5400x2700.png" ]]; then
                REPLY="../maps/$map_folder/$map_name.2004${month}.3x5400x2700.png"
                return 0
            fi
        done
    elif [[ "$name" == images/* && "$proposed" == ../maps/* &&
            "$previous" == "../assets/${proposed#../}" ]]; then
        REPLY="$proposed"
        return 0
    fi
    return 1
}

migrate_map_link() (
    local name="$1" previous="$2" target="$3" entry="$project_root/$1" temporary
    real_dir "${name:h}"
    [[ -L "$entry" && "$(readlink "$entry")" == "$previous" ]] ||
        fail "Preparation stopped at $name: link changed during confirmation"
    verify_target "$name" "$target"
    temporary=$(mktemp -d "$project_root/${name:h}/.map-link.XXXXXXXX") || fail "Cannot prepare $name relocation"
    trap 'rm -f -- "$temporary/link"; rmdir -- "$temporary"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
    ln -s -- "$target" "$temporary/link" || fail "Cannot prepare $name relocation"
    [[ -L "$entry" && "$(readlink "$entry")" == "$previous" ]] ||
        fail "Preparation stopped at $name: link changed during confirmation"
    # BSD mv -h replaces a directory symlink itself, including solarsystem.
    mv -fh -- "$temporary/link" "$entry" || fail "Cannot relocate $name"
    print -- "Relocated $name <- $target"
)

real_dir config
if [[ "$setup_mode" == apply ]]; then
    python_bin=$("$script_dir/run-totalmarker" --python-path) || {
        print -u2 -- "TotalMarker needs Python 3.11+; check Homebrew's prefix or set TOTALMARKER_PYTHON to its absolute path."
        exit 2
    }
    # Validate an existing shared choice separately from a temporary environment override.
    shared_python=$(unset TOTALMARKER_PYTHON; "$script_dir/run-totalmarker" --python-path) ||
        fail "Shared TotalMarker interpreter is unavailable; use Advanced Python to record a choice. A temporary TOTALMARKER_PYTHON override is not saved."
    print -- "Xplanet is expected to be installed. TotalMarker will use $python_bin."
    print -- "Preparation records a compatible interpreter for scheduled TotalMarker; existing choices are preserved."
    if [[ "$shared_python" != "$python_bin" ]]; then
        print -- "TOTALMARKER_PYTHON overrides this setup invocation; unpinned scheduled jobs use $shared_python."
    fi
    if [[ "$setup_defaults" == true ]]; then
        print -- "Preparing local configuration and links without prompts. Existing personal files are preserved."
    else
        print -- "Step 1: create missing personal configs, directories, map links and Earth marker,"
        print -- "        refresh choices come after preparation."
        print -- "        Restoring an existing setup? Copy your files into $project_root/config/ now,"
        print -- "        before confirming below. Setup preserves existing files."
        print -- "        Starting fresh? Continue without copying anything."
        print -- "        Setup preserves custom links and may relocate old links it manages."
        print -- "        Review $project_root/config/totalmarker.toml before any refresh."
        print -- "Step 2: optionally update the cloud image through your configured Xeric or custom provider."
        print -- "Step 3: optionally install and register Xplanet launchd jobs; this may start Xplanet."
        print -- "No Python package or virtual environment will be installed."
        if ! ask "Step 1) Continue with Xplanet preparation?"; then
            print -- "Setup cancelled without preparing files."
            exit 3
        fi
    fi
fi

# The migration prompt is a handoff: plan from the files that exist after it.
real_dir config
setup_v2=false
stock_desktop=false
missing_v2_binding=0
if [[ -f "$script_dir/lib/xplanet/v2-policy.zsh" ]]; then
    source "$script_dir/lib/xplanet/v2-policy.zsh" || exit 2
    if v2_desktop_requested; then
        setup_v2=true
        v2_load_policy
        # The native policy reader resolves only the installed stock scene
        # against a root other than the checkout.
        if [[ "$V2_SCENE_ROOT" != "$project_root" ]]; then
            stock_desktop=true
        fi
    fi
fi
if [[ "$setup_v2" == true ]]; then
    personal_names=(config/totalmarker.toml config/earth)
    personal_examples=(config/totalmarker.example.toml config/earth.example)
    if [[ -n "$V2_REACTIVE" ]]; then
        [[ -f "$V2_REACTIVE" && ! -L "$V2_REACTIVE" && "${V2_REACTIVE:A}" == "$V2_REACTIVE" ]] ||
            fail "the configured reactive policy must already exist: $V2_REACTIVE"
    elif [[ "$V2_SCENE" == "$project_root/config/xplanet.toml" ]]; then
        personal_names=(config/xplanet.toml "${personal_names[@]}")
        personal_examples=(config/xplanet.example.toml "${personal_examples[@]}")
    else
        [[ -f "$V2_SCENE" && ! -L "$V2_SCENE" && "${V2_SCENE:A}" == "$V2_SCENE" ]] ||
            fail "the configured TOML scene must already exist: $V2_SCENE"
    fi
    [[ -f "$project_root/.state/xplanet/renderer.path" ]] || missing_v2_binding=1
else
    personal_names=(config/xp.conf config/xp.def config/totalmarker.toml config/earth)
    personal_examples=(config/xp.conf.example config/xp.def.example
                       config/totalmarker.example.toml config/earth.example)
fi
missing_personal=()
existing_personal=()
for (( index=1; index<=${#personal_names}; index++ )); do
    example="$project_root/$personal_examples[index]"
    entry="$project_root/$personal_names[index]"
    if ! entry_exists "$entry"; then
        if [[ ! -f "$example" || -L "$example" ]]; then
            if [[ "$personal_names[index]" == config/xp.conf || "$personal_names[index]" == config/xp.def ]]; then
                fail "$personal_names[index] is missing; restore your own configuration in a separate 1.6.2 checkout, or use v2 TOML setup."
            fi
            fail "$personal_names[index] is missing; restore the shipped $personal_examples[index] before setup"
        fi
        missing_personal+=("$index")
    else
        [[ -f "$entry" && ! -L "$entry" ]] ||
            fail "$personal_names[index] must be a real regular file; review it before setup"
        existing_personal+=("$index")
    fi
done

if [[ "$setup_v2" == true ]]; then
    stock_maps=true
    if [[ "$EARTH_MAP_PRE" != stock ]]; then
        stock_maps=false
        map_folder="$EARTH_MAP_PRE"
        map_name="$EARTH_MAP_PRE"
    fi
else
    definition="$project_root/config/xp.def"
    if ! entry_exists "$definition"; then
        definition="$project_root/config/xp.def.example"
        [[ "$(grep -c '^XPLANET_BIN=' "$definition")" == 1 &&
           "$(grep -c '^XPLANET_BIN=$' "$definition")" == 1 ]] ||
            fail "config/xp.def.example needs one blank XPLANET_BIN= line; review your local legacy template"
    fi
    map_count=0
    stock_maps=false
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" =~ '^[[:space:]]*#' ]] && continue
        if [[ "$line" =~ '^[[:space:]]*(export[[:space:]]+)?EARTH_MAP_PRE[[:space:]]*=(.*)$' ]]; then
            (( map_count += 1 ))
            value="$match[2]"
            value="${value#"${value%%[![:space:]]*}"}"
            value="${value%"${value##*[![:space:]]}"}"
            if [[ ${#value} -ge 2 && "$value[1]" == "$value[-1]" && ( "$value[1]" == "'" || "$value[1]" == '"' ) ]]; then
                value="$value[2,-2]"
            fi
            if [[ "$value" == stock ]]; then
                stock_maps=true
            elif [[ "$value" =~ '^[A-Za-z0-9][A-Za-z0-9_.-]*$' ]]; then
                stock_maps=false
                map_folder="$value"
                map_name="$value"
            elif [[ "$value" =~ '^([A-Za-z0-9][A-Za-z0-9_.-]*)/([A-Za-z0-9][A-Za-z0-9_.-]*)$' ]]; then
                stock_maps=false
                map_folder="$match[1]"
                map_name="$match[2]"
            else
                fail "EARTH_MAP_PRE must be stock, a literal map set name, or a safe folder/name (legacy)"
            fi
        fi
    done < "$definition"
    (( map_count == 1 )) || fail "$definition needs one literal EARTH_MAP_PRE=stock or map set setting"
fi

directories=(arcs images logs markers satellites logs/totalmarker .state .state/totalmarker)
missing_dirs=()
for directory in "${directories[@]}"; do
    entry="$project_root/$directory"
    if ! entry_exists "$entry"; then
        missing_dirs+=("$directory")
    elif [[ ! -d "$entry" || -L "$entry" ]]; then
        fail "$directory must be a real directory"
    fi
done

link_names=(markers/earth)
link_targets=(../config/earth)
if [[ "$stock_maps" == false ]]; then
    month=$(date +%m)
    [[ "$month" == <-> && "$month" -ge 1 && "$month" -le 12 ]] || fail "Cannot determine Earth map month"
    # Legacy links for personal high-resolution seasonal maps.
    link_names=(images/earth.png images/lights.tiff images/bump.png images/specular.png markers/earth)
    link_targets=("../maps/$map_folder/$map_name.2004${month}.3x5400x2700.png"
                  ../maps/lights/earth_lights_4800.tiff
                  ../maps/bump/gebco_08_rev_elev_21600x10800.png
                  ../maps/specular/specular.png ../config/earth)
fi
solar_notice=''
if [[ -d "$project_root/maps/solarsystem" && ! -L "$project_root/maps/solarsystem" ]] ||
   entry_exists "$project_root/images/solarsystem"; then
    link_names+=(images/solarsystem)
    link_targets+=(../maps/solarsystem)
else
    solar_notice='No images/solarsystem link planned: maps/solarsystem is absent.'
fi
missing_links=()
migration_links=()
previous_links=()
for (( index=1; index<=${#link_names}; index++ )); do
    name="$link_names[index]"
    entry="$project_root/$name"
    if ! entry_exists "$entry"; then
        verify_target "$name" "$link_targets[index]"
        missing_links+=("$index")
    elif [[ -L "$entry" ]]; then
        previous=$(readlink "$entry") || fail "Cannot read $name"
        if managed_map_replacement "$name" "$previous" "$link_targets[index]"; then
            verify_target "$name" "$REPLY"
            migration_links+=("$index")
            previous_links[index]="$previous"
            link_targets[index]="$REPLY"
        else
            verify_target "$name" "$previous"
        fi
    elif [[ "$name" == images/solarsystem ]]; then
        [[ -d "$entry" ]] || fail "$name must be a real directory or safe internal link"
    else
        [[ -f "$entry" ]] || fail "$name must be a regular file or safe internal link"
    fi
done

if [[ "$setup_mode" == --dry-run ]]; then
    for directory in "${missing_dirs[@]}"; do print -- "Would mkdir $directory"; done
    for index in "${missing_links[@]}"; do
        print -- "Would link $link_names[index] <- $link_targets[index]"
    done
    for index in "${migration_links[@]}"; do
        print -- "Would relocate $link_names[index]: $previous_links[index] -> $link_targets[index]"
    done
    [[ -z "$solar_notice" ]] || print -- "$solar_notice"
    for index in "${missing_personal[@]}"; do
        print -- "Would copy $personal_names[index] <- $personal_examples[index]"
    done
    if (( missing_v2_binding )); then print -- "Would record v2 renderer binding"; fi
    exit 0
elif [[ "$setup_mode" == --check ]]; then
    if (( ${#missing_dirs} || ${#missing_links} || ${#migration_links} || ${#missing_personal} || missing_v2_binding )); then
        print -- "Preparation needed: $((${#missing_dirs} + ${#missing_links} + ${#migration_links} + ${#missing_personal} + missing_v2_binding)) entries"
        [[ -z "$solar_notice" ]] || print -- "$solar_notice"
        exit 1
    fi
    print -- "Directory/link preparation ready"
    [[ -z "$solar_notice" ]] || print -- "$solar_notice"
    exit 0
fi

if [[ "$setup_v2" == false ]]; then
    XPLANET_BIN=''
    XPLANET_HOME=''
    XPLANET_CONFIG=''
    source "$definition"
    configured_bin="$XPLANET_BIN"
    installed_bin="${XPLANET_INSTALLED_BIN:-}"
    if [[ -n "$installed_bin" && "$definition" != "$project_root/config/xp.def.example" ]]; then
        [[ "$(grep -c '^[[:space:]]*XPLANET_BIN=' "$definition")" == 1 ]] ||
            fail "config/xp.def needs exactly one XPLANET_BIN assignment; review it before setup"
    fi
    if [[ -n "$installed_bin" ]]; then
        # Install hands off its exact binary; setup owns the personal config edit.
        XPLANET_BIN="$installed_bin"
    elif [[ "$definition" == "$project_root/config/xp.def.example" ]]; then
        XPLANET_BIN=$(command -v xplanet) ||
            fail "No Xplanet executable found; run scripts/xplanet.sh install or put xplanet on PATH before setup"
    fi
    [[ "$XPLANET_HOME" == "$project_root" ]] || fail "$definition: XPLANET_HOME must equal this project root"
    [[ "$XPLANET_CONFIG" == "$project_root/config" ]] || fail "$definition: XPLANET_CONFIG must equal this project's config directory"
    [[ "$XPLANET_BIN" == /* && -x "$XPLANET_BIN" ]] ||
        fail "$definition: XPLANET_BIN must name an absolute installed executable; edit that setting or run scripts/xplanet.sh install"
fi

volcano_helper="$script_dir/lib/xplanet/volcano-setup.py"
[[ -f "$volcano_helper" && ! -L "$volcano_helper" ]] || fail "Missing regular volcano setup helper; restore it before setup"
volcano_config="$project_root/config/totalmarker.toml"
volcano_status() {
    real_dir config
    "$python_bin" -I -B "$volcano_helper" status "$1" || print -- unconfigured
}

interactive_setup=false
if [[ -t 0 && -t 1 ]]; then interactive_setup=true; fi

for index in "${migration_links[@]}"; do
    print -- "Relocate managed link $link_names[index]: $previous_links[index] -> $link_targets[index]"
done

real_dir config
for index in "${existing_personal[@]}"; do
    entry="$project_root/$personal_names[index]"
    [[ -f "$entry" && ! -L "$entry" ]] ||
        fail "Preparation stopped: $personal_names[index] changed during confirmation"
done
if [[ "$setup_v2" == false && -n "$installed_bin" && "$definition" != "$project_root/config/xp.def.example" &&
      "$configured_bin" != "$installed_bin" ]]; then
    [[ "$setup_defaults" == false ]] ||
        fail "Kept config/xp.def unchanged; set XPLANET_BIN or rerun guided setup to review the replacement"
    print -- "Installed Xplanet differs from config/xp.def; review the proposed binary change."
    if ! ask "Set XPLANET_BIN in config/xp.def to $installed_bin?"; then
        fail "Kept config/xp.def unchanged; set XPLANET_BIN before setup"
    fi
    real_dir config
    [[ -f "$definition" && ! -L "$definition" ]] ||
        fail "config/xp.def changed during confirmation; stopped before writing"
    replacement=$(printf 'XPLANET_BIN=%q' "$installed_bin")
    temporary=$(mktemp "$project_root/config/.xp.def.XXXXXX") ||
        fail "Could not prepare config/xp.def update"
    if ! {
        while IFS= read -r line || [[ -n "$line" ]]; do
            if [[ "$line" =~ '^[[:space:]]*XPLANET_BIN=' ]]; then
                print -r -- "$replacement"
            else
                print -r -- "$line"
            fi
        done < "$definition"
    } > "$temporary"; then
        rm -f -- "$temporary"
        fail "Could not prepare config/xp.def update"
    fi
    real_dir config
    [[ -f "$definition" && ! -L "$definition" ]] || {
        rm -f -- "$temporary"
        fail "config/xp.def changed during confirmation; stopped before writing"
    }
    mv -f -- "$temporary" "$definition" || {
        rm -f -- "$temporary"
        fail "Could not update config/xp.def"
    }
    print -- "Set XPLANET_BIN in config/xp.def to $installed_bin."
fi
for index in "${missing_personal[@]}"; do
    real_dir config
    example="$project_root/$personal_examples[index]"
    entry="$project_root/$personal_names[index]"
    [[ -f "$example" && ! -L "$example" ]] || fail "Preparation stopped: restore $personal_examples[index]"
    if [[ "$personal_names[index]" == config/xp.def ]]; then
        replacement=$(printf 'XPLANET_BIN=%q' "$XPLANET_BIN")
        (
            setopt noclobber
            while IFS= read -r line || [[ -n "$line" ]]; do
                if [[ "$line" == XPLANET_BIN= ]]; then
                    print -r -- "$replacement"
                else
                    print -r -- "$line"
                fi
            done < "$example" > "$entry"
        ) || fail "Preparation stopped at $personal_names[index]; existing files are never replaced"
    elif [[ "$entry" == "$project_root/config/xp.conf" &&
            -f "$project_root/maps/lights/earth_lights_4800.tiff" &&
            ! -e "$project_root/config/totalmarker.toml" ]]; then
        # New copies only. Keep the user's original map selector separate.
        (setopt noclobber; sed 's|^night_map=night.jpg$|night_map=.state/totalmarker/aurora/night-current|' "$example" > "$entry") ||
            fail "Preparation stopped at $personal_names[index]; existing files are never replaced"
    else
        (setopt noclobber; cat -- "$example" > "$entry") ||
            fail "Preparation stopped at $personal_names[index]; existing files are never replaced"
    fi
    print -- "Prepare copy $personal_names[index] <- $personal_examples[index]"
done
for directory in "${missing_dirs[@]}"; do
    parent="${directory:h}"
    [[ "$parent" == . ]] || real_dir "$parent"
    entry="$project_root/$directory"
    entry_exists "$entry" && fail "Preparation stopped at $directory: destination changed"
    mkdir -- "$entry" || fail "Preparation stopped at $directory"
    print -- "Prepare mkdir $directory"
done
for index in "${missing_links[@]}"; do
    name="$link_names[index]"
    target="$link_targets[index]"
    real_dir "${name:h}"
    verify_target "$name" "$target"
    entry="$project_root/$name"
    entry_exists "$entry" && fail "Preparation stopped at $name: destination changed"
    ln -s -- "$target" "$entry" || fail "Preparation stopped at $name"
    print -- "Prepare link $name <- $target"
done
for index in "${migration_links[@]}"; do
    migrate_map_link "$link_names[index]" "$previous_links[index]" "$link_targets[index]"
done
[[ -z "$solar_notice" ]] || print -- "$solar_notice"
if [[ ! -e "$project_root/config/totalmarker.python" && ! -L "$project_root/config/totalmarker.python" ]]; then
    source "$script_dir/lib/xplanet/python-runtime.zsh" || fail "missing Python runtime helper"
    (unset TOTALMARKER_PYTHON; python_save_selection "$shared_python" --if-missing) ||
        fail "Could not record the TotalMarker interpreter; prior preparation was retained"
    print -- "Recorded TotalMarker interpreter: $shared_python"
fi
if [[ "$setup_v2" == true ]]; then
    v2_save_renderer_binding || exit $?
fi
if [[ "$setup_defaults" == true ]]; then
    print -- "Setup complete. No feeds were refreshed, jobs registered or desktop started."
    if [[ "$OSTYPE" == linux* ]] && ! command -v launchctl >/dev/null 2>&1; then
        print -- "See docs/portable-install.md for Linux wallpaper and data refresh setup."
    else
        print -- "Run scripts/xplanet.sh start when ready, or scripts/xplanet.sh setup to review automation."
    fi
    exit 0
fi
# The separate exploration flow never silently applies proposed desktop files.
print -- "Explore sample views with scripts/xplanet.sh config; saving there does not apply setup settings."
print -- "Review or edit $project_root/config/totalmarker.toml now."
print -- "The file controls feed sources, styling and cloud credentials."
print -- "Existing personal settings are preserved; no credentials are collected here."
aurora_bound() {
    if [[ "$setup_v2" == false ]]; then
        grep -Fqx 'night_map=.state/totalmarker/aurora/night-current' "$project_root/config/xp.conf"
        return $?
    fi
    # A reactive policy can switch away from any single managed night map.
    [[ -z "$V2_REACTIVE" && -f "$V2_SCENE" && ! -L "$V2_SCENE" && "${V2_SCENE:A}" == "$V2_SCENE" ]] || return 1
    "$python_bin" -I -B -c '
import os, stat, sys, tomllib
try:
    fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError
        raw = stream.read(2**20 + 1)
    if len(raw) > 2**20:
        raise ValueError
    night = tomllib.loads(raw.decode("utf-8"))["maps"]["night"]
    sys.exit(0 if night == ".state/totalmarker/aurora/night-current" else 1)
except (KeyError, OSError, TypeError, ValueError):
    sys.exit(1)
' "$V2_SCENE"
}
failures=()
refresh_products=()
refresh_reasons=()
launcher="$project_root/scripts/xplanet.sh"
cloud_selected=false
offer_live_refreshes() {
    local_reply=''
    read -r "local_reply?Press Enter after reviewing the TOML, or type q to stop: " ||
        fail "input ended before marker refresh"
    if [[ "$local_reply" == [Qq] ]]; then
        print -- "Setup stopped before live marker refresh; preparation was retained."
        exit 3
    fi
    if aurora_bound; then
        "$script_dir/run-totalmarker" aurora --prepare ||
            fail "Aurora night-map preparation stopped; fix the TotalMarker error shown above, then rerun setup"
    fi

    setup_options=$("$script_dir/run-totalmarker" setup-options) || {
        [[ -z "$setup_options" ]] || print -r -u2 -- "$setup_options"
        fail "Could not read enabled TotalMarker options; fix the error above and rerun setup"
    }
    setup_has() {
        [[ $'\n'"${setup_options}"$'\n' == *$'\n'"$1"$'\n'* ]]
    }

    record_refresh_result() {
        local product="$1" exit_code="$2" output="$3" reason='' message='' outcome=''
        # Require JSON object shape; plutil validates syntax and field types.
        # An exit-1 warning must be a failed TotalMarker result, not a broken
        # interpreter or launcher. plutil alone also accepts XML plists.
        if [[ "$output" == \{*\} && "$output" == *'"outcome"'* &&
              "$output" == *'"message"'* ]]; then
            message=$(/usr/bin/plutil -extract message raw -expect string -o - - \
                <<< "$output" 2>/dev/null) || message=''
        fi
        if (( exit_code == 1 )) && [[ -n "$message" ]]; then
            outcome=$(/usr/bin/plutil -extract outcome raw -expect string -o - - \
                <<< "$output" 2>/dev/null) || outcome=''
        fi
        if (( exit_code == 1 )) && [[ "$outcome" == failed ]]; then
            refresh_products+=("$product")
            refresh_reasons+=("$message")
            print -u2 -- "$product refresh failed; continuing setup with a warning."
        else
            if (( exit_code == 1 )); then
                reason="command exited with status 1 without a valid failed TotalMarker result"
            elif [[ -n "$message" ]]; then
                reason="$message"
            elif [[ -z "$output" ]]; then
                reason="command exited with status $exit_code without a result"
            else
                reason="command exited with status $exit_code; see detailed result above"
            fi
            failures+=("$product refresh: $reason (exit $exit_code). Fix the cause, then retry: ${(q)launcher} $product")
            print -u2 -- "$product refresh could not complete; setup will report a core failure."
        fi
    }

    volcano_ready() {
        [[ "$(volcano_status "$volcano_config")" == ready ]]
    }
    marker_products=(quake storm)
    if volcano_ready; then
        marker_products+=(volcano)
    else
        print -- "Volcanoes disabled or source not configured; skipping its refresh and new automation."
        print -- "To enable it later, choose a source in config/totalmarker.toml and run setup again."
    fi
    for product in "${marker_products[@]}"; do
        if ask "Refresh $product markers now?"; then
            if [[ "$product" == volcano ]] && ! volcano_ready; then
                print -- "Volcano source is no longer configured; not refreshing."
                continue
            fi
            product_output=$("$script_dir/run-totalmarker" "$product")
            product_status=$?
            [[ -z "$product_output" ]] || print -r -- "$product_output"
            if (( product_status != 0 )); then
                record_refresh_result "$product" "$product_status" "$product_output"
            fi
        fi
    done
    if [[ "$interactive_setup" == false && ${marker_products[-1]} != volcano ]]; then
        # Keep scripted yes/no answers for clouds and automation in their original
        # positions, without giving a skipped volcano answer any side effect.
        read -r 'answer?Volcano refresh skipped. Continue: ' ||
            fail "input ended before cloud refresh"
    fi

    for product in aurora norad eclipse; do
        if ! setup_has "$product"; then
            print -- "$product is disabled in TotalMarker; skipping its first refresh."
        elif [[ "$interactive_setup" == false ]]; then
            print -- "$product is enabled; scripted setup leaves the optional refresh to scripts/xplanet.sh $product."
        elif ask "Refresh $product now?"; then
            product_output=$("$script_dir/run-totalmarker" "$product")
            product_status=$?
            [[ -z "$product_output" ]] || print -r -- "$product_output"
            if (( product_status != 0 )); then
                record_refresh_result "$product" "$product_status" "$product_output"
            fi
        else
            print -- "Skipped first $product refresh; automation is chosen separately."
        fi
    done
    if setup_has compact-labels; then
        product_output=$("$script_dir/run-totalmarker" labels)
        product_status=$?
        [[ -z "$product_output" ]] || print -r -- "$product_output"
        if (( product_status != 0 )); then
            record_refresh_result labels "$product_status" "$product_output"
        fi
    fi

    if ask "Step 2) Update the cloud image using the configured provider?"; then
        cloud_selected=true
        product_output=$("$script_dir/run-totalmarker" clouds)
        product_status=$?
        [[ -z "$product_output" ]] || print -r -- "$product_output"
        if (( product_status != 0 )); then
            record_refresh_result clouds "$product_status" "$product_output"
        fi
    fi
}

if [[ "$stock_desktop" == true ]]; then
    print -- "The stock desktop shows no managed live feeds; no feed refresh or scheduling will be offered."
    print -- "Existing registrations are left unchanged."
else
    offer_live_refreshes
fi

automation_requested=false
skipped_automation=()
if [[ "$OSTYPE" == linux* ]] && ! command -v launchctl >/dev/null 2>&1; then
    print -- "Linux: launchd automation is not available. See docs/portable-install.md for wallpaper setup and schedule feeds separately."
elif ask "Step 3) Install and register Xplanet automation?"; then
    automation_requested=true
    source "$script_dir/lib/xplanet/wallpaper-backends.zsh" || fail "missing wallpaper backend helper"
    resolve_desktop_layer_helper "$XPLANET_BIN" || fail "$REPLY; no automation was registered"
    # Recheck the actual desktop selection after preparation and optional
    # refreshes. LaunchAgent registration alone cannot report a RunAtLoad
    # refusal; preflight before touching any of the selected registrations.
    if [[ "$setup_v2" == true ]] || desktop_needs_map_codec_check; then
        (
            source "$script_dir/lib/xplanet/display.zsh" || fail "missing desktop helpers; no automation was registered"
            typeset -a desktop_args
            desktop_command
            require_desktop_layer "no automation was registered"
        ) || {
            preflight_status=$?
            print -ru2 -- "Desktop preflight failed; no automation was registered by this setup attempt. Existing registrations and preparation were left in place."
            print -ru2 -- "Fix the error above, then retry: ${(q)launcher} setup"
            exit "$preflight_status"
        }
    fi
    arguments=(--home "${HOME:-}")
    jobs=(start)
    if [[ "$stock_desktop" == true ]]; then
        arguments+=(--stock-only)
    else
        if [[ "$setup_v2" == true && "$stock_maps" == true ]]; then
            arguments+=(--skip-monthly)
        else
            jobs+=(earth-map)
        fi
        jobs+=(quake storm)
        if volcano_ready; then
            jobs+=(volcano)
        else
            arguments+=(--exclude-volcano)
        fi
        for product in aurora norad eclipse; do
            if [[ "$product" == aurora ]] && setup_has aurora && ! aurora_bound; then
                print -- "Aurora refresh is enabled, but the scene is not using its night map; skipping the five-minute job."
            elif setup_has "$product"; then
                arguments+=("--include-$product")
                jobs+=("$product")
            fi
        done
        if [[ "$cloud_selected" == true ]]; then
            arguments+=(--include-clouds)
            jobs+=(clouds)
        fi
    fi # custom automation
    if ! command -v launchctl >/dev/null 2>&1; then
        print -u2 -- "launchctl is unavailable; no jobs were registered."
        failures+=("launchd unavailable")
    elif [[ -z "${HOME:-}" || "$HOME" != /* ]]; then
        print -u2 -- "HOME must be an absolute path; no jobs were registered."
        failures+=("launchd home")
    elif ! launchd_plan=$(prepare_launchd_files "${arguments[@]}"); then
        [[ -z "$launchd_plan" ]] || print -r -- "$launchd_plan"
        print -u2 -- "launchd file preparation failed; no jobs were registered by this setup attempt."
        print -u2 -- "The entire selected automation batch was blocked: ${(j:, :)jobs}."
        print -u2 -- "Existing launchd registrations and personal plists were left unchanged; a running desktop does not prove marker jobs are registered."
        print -ru2 -- "Resolve the reported launchd preparation error. If editing a personal plist, preserve its schedule and update the source template, if you maintain one; then retry: ${(q)launcher} setup"
        failures+=("launchd preparation: selected automation batch not registered; see the plist error above")
    else
        for plan_line in "${(@f)launchd_plan}"; do
            [[ "$plan_line" == 'XPLANET_SETUP_SKIPPED '* ]] || print -r -- "$plan_line"
        done
        print -- "The desktop uses the fileless layer. No Finder Automation approval is needed."
        for job in "${jobs[@]}"; do
            if [[ $'\n'"${launchd_plan}"$'\n' == *$'\n'"XPLANET_SETUP_SKIPPED $job"$'\n'* ]]; then
                skipped_automation+=("$job")
                continue
            fi
            agent="$HOME/Library/LaunchAgents/local.xplanet.$job.plist"
            label="local.xplanet.$job"
            if launchctl print "gui/$EUID/$label" >/dev/null 2>&1; then
                print -- "Already registered: $label (left unchanged; loaded settings were not reverified)."
                continue
            fi
            if ! launchctl load -w "$agent"; then
                print -u2 -- "launchd could not load $job; review installed job status."
                failures+=("launchd $job load")
            elif ! launchctl print "gui/$EUID/local.xplanet.$job" >/dev/null 2>&1; then
                print -u2 -- "launchd did not confirm registration of $job."
                failures+=("launchd $job registration")
            fi
        done
        print -- "Xplanet automation file preparation and registration checks finished."
    fi
fi

if (( ${#refresh_products} )); then
    print -u2 -- "Optional refresh warning(s):"
    for (( index=1; index<=${#refresh_products}; index++ )); do
        print -r -u2 -- "  $refresh_products[index]: $refresh_reasons[index]"
        print -r -u2 -- "    Retry: ${(q)launcher} $refresh_products[index]"
    done
    print -u2 -- "Setup did not remove prior product output. If present, it may be stale."
    print -u2 -- "If no previous output exists, that layer is unavailable until a successful refresh."
fi
if (( ${#skipped_automation} )); then
    print -u2 -- "Skipped optional automation (needs review): ${(j:, :)skipped_automation}."
    print -u2 -- "Existing definitions were preserved. Review the paths above, then rerun setup to register those jobs."
fi
if (( ${#failures} )); then
    print -u2 -- "Setup finished with ${#failures} failed core step(s):"
    for failure in "${failures[@]}"; do
        print -r -u2 -- "  $failure"
    done
    exit 1
fi
# fpath is normally local to the caller's interactive shell. Ask for an
# explicit directory rather than guessing from this script's startup settings.
offer_zsh_completion() (
    local directory temporary="" source_file="$script_dir/completions/_xplanet.sh"
    [[ -f "$source_file" && ! -L "$source_file" ]] || return 0
    print -- 'Optional zsh tab completion for xplanet.sh. In your interactive zsh, list the search directories with:'
    print -r -- '  print -rl -- $fpath'
    if ! read -r 'directory?Existing fpath directory to copy _xplanet.sh into (Enter to skip): ' ||
            [[ -z "$directory" ]]; then
        return 0
    fi
    if [[ "$directory" == '~/'* ]]; then
        if [[ "${HOME:-}" != /* ]]; then
            print -u2 -- 'Skipped zsh completion: enter an absolute directory; HOME is unavailable.'
            return 0
        fi
        directory="$HOME/${directory#\~/}"
    fi
    # Accept a trailing slash without accepting symlinks or relative paths.
    while [[ "$directory" == ?*/ ]]; do directory="${directory%/}"; done
    if [[ "$directory" != /* || "$directory" == *[[:cntrl:]]* ]] ||
            ! builtin cd -q -P -- "$directory" 2>/dev/null ||
            [[ "$PWD" != "$directory" || ! -O . || ! -w . || ! -x . ]]; then
        print -u2 -- 'Skipped zsh completion: choose an existing, writable directory you own without symlinks.'
        return 0
    fi
    if [[ -e ./_xplanet.sh || -L ./_xplanet.sh ]]; then
        if [[ -f ./_xplanet.sh && ! -L ./_xplanet.sh ]] &&
                /usr/bin/cmp -s -- "$source_file" ./_xplanet.sh; then
            print -r -- "Zsh completion is already installed: $directory/_xplanet.sh"
        else
            print -ru2 -- "Skipped zsh completion: existing $directory/_xplanet.sh was left unchanged."
        fi
        return 0
    fi
    # cd pins the chosen directory. Publish the complete copy with an
    # exclusive hard link; link never replaces or descends into its target.
    trap '[[ -z "$temporary" ]] || /bin/rm -f -- "$temporary"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
    if ! temporary=$(/usr/bin/mktemp .xplanet-completion.XXXXXXXX) ||
            ! /bin/cat -- "$source_file" > "$temporary" ||
            ! /bin/link "./$temporary" ./_xplanet.sh; then
        print -u2 -- 'Could not install zsh completion. Other setup steps are unchanged.'
        return 0
    fi
    print -r -- "Installed zsh completion: $directory/_xplanet.sh"
    print -- 'Open a new zsh session that already runs compinit to use it. No shell configuration was changed.'
)
if (( ${#skipped_automation} && ${#refresh_products} )); then
    print -- "Setup complete with refresh and automation warnings."
elif (( ${#skipped_automation} )); then
    print -- "Setup complete with automation warnings."
elif (( ${#refresh_products} )); then
    print -- "Setup complete with refresh warnings."
else
    print -- "Setup complete."
fi
if [[ "$automation_requested" == true ]]; then
    print -- "Desktop startup is asynchronous; registration does not confirm a visible update."
    print -- "If no frame appears, check $project_root/logs/xplanet-error.log."
fi

if [[ "$interactive_setup" == true ]]; then
    offer_zsh_completion
fi

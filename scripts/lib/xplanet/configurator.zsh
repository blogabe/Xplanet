# Separate configurator module: save proposed files or cancel, never apply jobs.
configure_xplanet() {
    local configurator_status
    "$script_dir/run-configurator" "$@"
    configurator_status=$?
    case "$configurator_status" in
        0) case "${1:-}" in
               --prepare) configuration_result=prepared ;;
               --help|-h|--guide|--review-scene|--preview-pack|--export-handoff|--check-handoff|--apply-handoff|--select-revision|--use-legacy|--show-selection|--review-toml-handoff|--select-toml-handoff|--use-custom-toml|--show-toml-selection) configuration_result=info ;;
               *) configuration_result=saved ;;
           esac ;;
        5) configuration_result=uncertain ;;
        129|130|143) configuration_result=interrupted ;;
        3) configuration_result=cancelled ;;
        4) configuration_result=unavailable ;;
        *) configuration_result=failed ;;
    esac
    return "$configurator_status"
}

configurator_confirm() {
    local answer
    print -n -- "$1 [y/N] "
    IFS= read -r answer && [[ "$answer" == [Yy] ]]
}

# Shared by bare interactive config and the Configurator menu item.
# Explicit options, existing environments and unsafe paths are never repaired here.
configure_xplanet_interactive() {
    local confirm="$1" result directory
    local runtime="$project_root/.state/configurator"
    XPLANET_CONFIGURATOR_OFFER_PREPARE=1 configure_xplanet
    result=$?
    [[ "$configuration_result" == unavailable && -t 0 && -t 1 ]] || return "$result"
    if [[ -e "$runtime/venv" || -L "$runtime/venv" ]]; then
        print -- "The existing private environment is not ready. Follow config --guide to rebuild it; preserve recovery drafts."
        return "$result"
    fi
    for directory in "$project_root/.state" "$runtime"; do
        [[ ! -L "$directory" && ( ! -e "$directory" || -d "$directory" ) ]] || return "$result"
    done
    [[ ! -L "$runtime/lock.sha256" && ( ! -e "$runtime/lock.sha256" || -f "$runtime/lock.sha256" ) ]] ||
        return "$result"
    print -- "The configurator needs a private Textual environment for this checkout."
    print -- "Preparation downloads pinned packages from PyPI; it does not change desktop setup or the selected Python."
    if ! "$confirm" "Prepare the configurator now?"; then
        configuration_result=cancelled
        return 3
    fi
    configure_xplanet --prepare || return $?
    configure_xplanet
}

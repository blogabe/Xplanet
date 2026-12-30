# Private zsh helpers, sourced by xplanet.sh after root discovery.

update_xplanet() {
    local update_branch update_starting_head update_target
    local update_remote update_source_ref update_tracking_ref update_fetched_target
    local update_git_dir update_lock_fd update_recovery update_result
    local rollback_start='' rollback_target='' rollback_package=''
    local package_formula=blogabe/xplanet/xplanet package_binary=xplanet
    if [[ "${local_package:-v1}" == v2 ]]; then
        v2_desktop_requested || fail "xplanet2 update requires a v2 TOML checkout"
        package_formula="blogabe/xplanet/${local_v2_formula:-xplanet2}"
        package_binary=xplanet2
    elif v2_desktop_requested; then
        # An implicit update uses only the formula attached to the saved
        # v2 binding, never an ambient command or the other variant.
        local brew_query
        brew_query=$(command -v brew) ||
            fail "use update --homebrew-v2 or --homebrew-v2-cspice with the matching Homebrew installation"
        v2_homebrew_bound_formula "$brew_query" ||
            fail "cannot identify the bound Homebrew variant; use update --homebrew-v2 or --homebrew-v2-cspice explicitly"
        package_formula="$REPLY"
        package_binary=xplanet2
        local_package=v2
    fi
    local package_file="${package_formula:t}.rb"
    update_git_dir=$(git -C "$project_root" rev-parse --absolute-git-dir) ||
        fail "update requires a Git checkout"
    update_recovery="$update_git_dir/xplanet-update-recovery"
    update_result="$update_git_dir/xplanet-update-result"
    local lock="$update_git_dir/xplanet-update.lock"
    [[ ! -L "$lock" && ( ! -e "$lock" || -f "$lock" ) ]] ||
        fail "invalid Xplanet update lock"
    zmodload zsh/system && (umask 077; : >> "$lock") &&
        zsystem flock -t 0 -f update_lock_fd "$lock" ||
        fail "could not lock this checkout for update; check whether another update is running"
    {
        if [[ -f "$update_result" && ! -L "$update_result" && -O "$update_result" ]]; then
            local last_result=''
            IFS= read -r last_result < "$update_result"
            [[ -z "$last_result" ]] || print -- "Previous Xplanet update: $last_result"
            rm -f -- "$update_result" || fail "could not clear the previous update result"
        fi
        prepare_update_repository
        read_update_recovery
        update_tap_formula "$@"
    } always {
        zsystem flock -u "$update_lock_fd"
    }
}

# Store only validated data in per-worktree Git metadata; never source it.
write_update_record() {
    local destination="$1" tmp; shift
    [[ ! -L "$destination" && ( ! -e "$destination" || ( -f "$destination" && -O "$destination" ) ) ]] ||
        return 1
    tmp=$(umask 077; mktemp "$update_git_dir/.xplanet-update.XXXXXXXX") || return 1
    if ! print -rl -- "$@" > "$tmp" || ! mv -f -- "$tmp" "$destination"; then
        rm -f -- "$tmp"
        return 1
    fi
}

read_update_recovery() {
    [[ -e "$update_recovery" || -L "$update_recovery" ]] || return 0
    local format branch extra='' recorded_package=''
    [[ -f "$update_recovery" && ! -L "$update_recovery" && -O "$update_recovery" ]] &&
        {
            IFS= read -r format && IFS= read -r branch && IFS= read -r rollback_start &&
                IFS= read -r rollback_target && IFS= read -r rollback_package &&
                { if [[ "$format" == 2 ]]; then IFS= read -r recorded_package; else true; fi; } &&
                ! IFS= read -r extra && [[ -z "$extra" ]]
        } < "$update_recovery" ||
        fail "invalid update recovery record; review $update_recovery before retrying"
    [[ ( ( "$format" == 1 && "$package_binary" == xplanet ) ||
         ( "$format" == 2 && "$recorded_package" == "$package_formula" ) ) &&
       "$branch" == "$update_branch" &&
       "$rollback_start" =~ '^[0-9a-f]{40,64}$' &&
       "$rollback_target" =~ '^[0-9a-f]{40,64}$' &&
       ( "$rollback_package" == unavailable || "$rollback_package" =~ '^[0-9a-f]{64}$' ) ]] &&
        git -C "$project_root" merge-base --is-ancestor "$rollback_start" "$rollback_target" ||
        fail "update recovery record does not match this checkout; review $update_recovery before retrying"
    if [[ "$update_starting_head" == "$rollback_start" ]]; then
        # Interrupted before the fast-forward or after successfully restoring HEAD.
        rm -f -- "$update_recovery" || fail "could not clear completed launcher rollback"
        rollback_start='' rollback_target='' rollback_package=''
    elif [[ "$update_starting_head" != "$rollback_target" ]]; then
        fail "launcher changed since the interrupted update; review $update_recovery before retrying"
    else
        print -- "Resuming the previous Xplanet update with its original rollback point."
        if [[ "$update_target" != "$rollback_target" ]]; then
            print -- "The upstream launcher has advanced again. Run update again after this attempt to take the newer launcher."
            update_target=$rollback_target
        fi
    fi
}

update_package_digest() {
    local snapshot digest
    snapshot=$(update_package_fingerprint "$1") || return 1
    digest=$(print -r -- "$snapshot" | shasum -a 256) || return 1
    print -r -- "${digest%% *}"
}

# Run the destructive portion with no controlling terminal and outside the
# launcher's process group. Ignoring signals in zsh is not sufficient: a
# command substitution or Git can install its own handlers.
rollback_update_worker() {
    local project_root="$1" git_bin="$2" brew_bin="$3" update_branch="$4"
    local rollback_start="$5" rollback_target="$6" rollback_package="$7" update_recovery="$8"
    local package_formula="$9" package_binary="${10}" prefix digest
    prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix --installed "$package_formula") &&
        digest=$(update_package_digest "$prefix") &&
        [[ "$digest" == "$rollback_package" ]] || return 10
    restore_launcher_after_reinstall_failure "$git_bin" || return $?
    # A stale record is harmless once HEAD has returned to the original commit.
    rm -f -- "$update_recovery" || return 14
}

recover_update_rebuild() {
    local name program='' worker_status
    # The launcher remains alive and holds the checkout lock until the worker exits.
    setopt localtraps
    trap '' INT HUP TERM
    rollback_detail='no launcher rollback was needed'
    [[ -n "$rollback_start" ]] || return 1
    rollback_detail='no rollback was performed: the previous Homebrew install could not be verified'
    [[ "$rollback_package" != unavailable ]] || return 1

    # Use the functions already loaded by the running launcher, not files that
    # may have changed when the checkout advanced. All paths/values are argv.
    for name in v2_homebrew_package_layout update_package_fingerprint update_package_digest \
                restore_launcher_after_reinstall_failure rollback_update_worker; do
        program+="$name () {
${functions[$name]}
}
"
    done
    program+='rollback_update_worker "$@"'
    "$rollback_python" -I -S -B -c '
import subprocess
import sys

raise SystemExit(subprocess.run(
    sys.argv[1:], start_new_session=True,
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
).returncode)
' /bin/zsh -f -c "$program" xplanet-rollback "$project_root" "$git_bin" "$brew_bin" "$update_branch" \
        "$rollback_start" "$rollback_target" "$rollback_package" "$update_recovery" "$package_formula" "$package_binary"
    worker_status=$?
    case "$worker_status" in
        0) return 0 ;;
        14) print -u2 -- 'Could not clear the completed rollback record.'; return 0 ;;
        10) ;;
        11) rollback_detail='no rollback was performed: the launcher branch or commit changed; review the checkout' ;;
        12) rollback_detail='no rollback was performed: local tracked changes were left intact; review with git status' ;;
        *) rollback_detail='launcher rollback could not be confirmed; run git status and preserve local changes before retrying'
           rollback_uncertain=true ;;
    esac
    return 1
}

interrupted_update_rebuild() {
    local signal_name="$1" exit_code="$2" message
    # For a foreground command zsh runs these handlers after reaping the child.
    # Don’t let a second signal interrupt the rollback or its outcome record.
    trap '' INT HUP TERM
    if recover_update_rebuild; then
        message="Interrupted ($signal_name); restored the previous launcher and verified the previous renderer is intact."
    elif [[ "$rebuild_started" == true && "$rollback_uncertain" == false ]] &&
         verify_updated_package && clear_verified_update_record; then
        message="Interrupted ($signal_name); the rebuilt renderer was verified. The desktop was not restarted. ${${retained_keg:+Review and apply the selected scene again, then run xplanet.sh restart.}:-Run xplanet.sh restart if you want to reload the desktop.}"
    else
        retained_keg_outcome
        message="Interrupted ($signal_name); $rollback_detail. Check the launcher and Homebrew before restarting.$REPLY"
    fi
    write_update_record "$update_result" "$message" ||
        print -u2 -- 'Could not save the interrupted update result.'
    print -u2 -- "xplanet.sh: $message"
    exit "$exit_code"
}

# No package is restored here; Homebrew must have preserved the original one.
update_package_fingerprint() {
    local prefix="$1" helper="$1/bin/xplanet-desktop"
    if [[ "$package_binary" == xplanet2 ]]; then
        v2_homebrew_package_layout "$prefix" || return 1
        helper="$REPLY"
    fi
    [[ -x "$prefix/bin/$package_binary" ]] || return 1
    "$prefix/bin/$package_binary" -version >/dev/null 2>&1 || return 1
    print -r -- "${prefix:A}"
    shasum -a 256 "$prefix/INSTALL_RECEIPT.json" "$prefix/bin/$package_binary" || return 1
    if [[ "$package_binary" == xplanet2 || -e "$helper" || -L "$helper" ]]; then
        [[ -x "$helper" ]] || return 1
        shasum -a 256 "$helper" || return 1
    fi
}

restore_launcher_after_reinstall_failure() {
    local git_bin="$1" branch head dirty
    [[ "$rollback_target" != "$rollback_start" ]] || return 11
    branch=$("$git_bin" -C "$project_root" symbolic-ref --quiet --short HEAD) || return 11
    head=$("$git_bin" -C "$project_root" rev-parse --verify 'HEAD^{commit}') || return 11
    [[ "$branch" == "$update_branch" && "$head" == "$rollback_target" ]] || return 11
    dirty=$("$git_bin" -C "$project_root" status --porcelain=v1 --untracked-files=no) || return 13
    [[ -z "$dirty" ]] || return 12
    # A non-forced checkout also refuses collisions with untracked or ignored files.
    "$git_bin" -C "$project_root" -c core.hooksPath=/dev/null checkout \
        --no-overwrite-ignore -B "$update_branch" "$rollback_start" || return 13
}

prepare_update_repository() {
    local git_bin branch remote source_ref tracking_ref current_root dirty target starting_head
    git_bin=$(command -v git) || fail "Git is required for update"
    current_root=$("$git_bin" -C "$project_root" rev-parse --show-toplevel) ||
        fail "update requires a Git checkout"
    [[ "$current_root" == "$project_root" ]] ||
        fail "update must run from this project's checkout root"
    branch=$("$git_bin" -C "$project_root" symbolic-ref --quiet --short HEAD) ||
        fail "update requires a checked-out branch"
    starting_head=$("$git_bin" -C "$project_root" rev-parse --verify 'HEAD^{commit}') ||
        fail "could not inspect the current commit"
    remote=$("$git_bin" -C "$project_root" config --get "branch.$branch.remote") ||
        fail "branch $branch has no configured upstream remote"
    source_ref=$("$git_bin" -C "$project_root" config --get "branch.$branch.merge") ||
        fail "branch $branch has no configured upstream branch"
    [[ "$remote" != . && "$source_ref" == refs/heads/* ]] ||
        fail "update requires a remote branch upstream"
    "$git_bin" -C "$project_root" remote get-url "$remote" >/dev/null ||
        fail "configured upstream remote $remote is unavailable"
    dirty=$("$git_bin" -C "$project_root" status --porcelain=v1 --untracked-files=no) ||
        fail "could not inspect local changes"
    if [[ -n "$dirty" ]]; then
        if [[ -e "$update_recovery" || -L "$update_recovery" ]]; then
            fail "local tracked changes exist and an update recovery record remains; review git status before retrying: $update_recovery"
        fi
        fail "local tracked changes exist; commit or handle them before update"
    fi
    tracking_ref=$("$git_bin" -C "$project_root" for-each-ref --format='%(upstream)' "refs/heads/$branch") ||
        fail "could not inspect the configured upstream tracking ref"
    [[ "$tracking_ref" == refs/remotes/* ]] ||
        fail "update requires a remote-tracking upstream ref"
    print -- "Checking the configured Git upstream..."
    "$git_bin" -C "$project_root" fetch --no-tags --no-recurse-submodules \
        --refmap= "$remote" "$source_ref:$tracking_ref" || fail "could not fetch configured upstream"
    target=$("$git_bin" -C "$project_root" rev-parse --verify 'FETCH_HEAD^{commit}') ||
        fail "fetched upstream is not a commit"
    [[ "$("$git_bin" -C "$project_root" symbolic-ref --quiet --short HEAD)" == "$branch" &&
       "$("$git_bin" -C "$project_root" rev-parse --verify 'HEAD^{commit}')" == "$starting_head" ]] ||
        fail "checkout changed during fetch; update stopped"
    [[ "$("$git_bin" -C "$project_root" config --get "branch.$branch.remote")" == "$remote" &&
       "$("$git_bin" -C "$project_root" config --get "branch.$branch.merge")" == "$source_ref" &&
       "$("$git_bin" -C "$project_root" for-each-ref --format='%(upstream)' "refs/heads/$branch")" == "$tracking_ref" ]] ||
        fail "upstream changed during fetch; update stopped"
    dirty=$("$git_bin" -C "$project_root" status --porcelain=v1 --untracked-files=no) ||
        fail "could not recheck local changes"
    [[ -z "$dirty" ]] || fail "local tracked changes appeared during fetch; update stopped"
    "$git_bin" -C "$project_root" merge-base --is-ancestor "$starting_head" "$target" ||
        fail "upstream diverged; update requires a fast-forward"
    update_branch=$branch
    update_starting_head=$starting_head
    update_target=$target
    update_fetched_target=$target
    update_remote=$remote
    update_source_ref=$source_ref
    update_tracking_ref=$tracking_ref
}

advance_update_repository() {
    local dirty
    [[ "$("$git_bin" -C "$project_root" symbolic-ref --quiet --short HEAD)" == "$update_branch" &&
       "$("$git_bin" -C "$project_root" rev-parse --verify 'HEAD^{commit}')" == "$update_starting_head" ]] ||
        fail "checkout changed during Homebrew review; update stopped"
    [[ "$("$git_bin" -C "$project_root" config --get "branch.$update_branch.remote")" == "$update_remote" &&
       "$("$git_bin" -C "$project_root" config --get "branch.$update_branch.merge")" == "$update_source_ref" &&
       "$("$git_bin" -C "$project_root" for-each-ref --format='%(upstream)' "refs/heads/$update_branch")" == "$update_tracking_ref" &&
       "$("$git_bin" -C "$project_root" rev-parse --verify "$update_tracking_ref^{commit}")" == "$update_fetched_target" ]] ||
        fail "upstream changed during Homebrew review; update stopped"
    dirty=$("$git_bin" -C "$project_root" status --porcelain=v1 --untracked-files=no) ||
        fail "could not recheck local changes"
    [[ -z "$dirty" ]] || fail "local tracked changes appeared during Homebrew review; update stopped"
    "$git_bin" -C "$project_root" -c core.hooksPath=/dev/null \
        merge --ff-only --no-autostash --no-overwrite-ignore "$update_target" ||
        fail "fast-forward blocked by local files or another checkout change"
}

guard_update_scene_selection() {
    local selector="$project_root/config/desktop.scene"
    local toml_selector="$project_root/config/desktop-v2.scene"
    retained_keg='' retained_digest=''
    if [[ -e "$toml_selector" || -L "$toml_selector" ]]; then
        plan_retained_keg ||
            fail "a TOML Configurator scene is selected, and this update cannot keep the renderer it was reviewed with: $REPLY. The selection, launcher, and renderer were not changed. See Homebrew updates with a selected scene in docs/management.md."
    fi
    if [[ -e "$selector" || -L "$selector" ]]; then
        fail "a Configurator scene is selected and may be bound to the renderer Homebrew is about to replace. Use 'config --show-selection' then 'config --use-legacy --expect-selected CURRENT_ID' with the displayed ID before updating. For v2, review and Apply your TOML scene after rebuilding. The selection and renderer were not changed."
    fi
}

# A selected scene names the exact executable it was reviewed with. Only a
# version upgrade installs beside that keg; a reinstall, or a recipe change at
# the same version, replaces it. Refuse whenever the old keg would not survive.
plan_retained_keg() {
    local keg="${prefix:A}" metadata available revision
    REPLY='only an xplanet2 version upgrade can keep it'
    [[ "$package_binary" == xplanet2 ]] || return 1
    REPLY='the installed keg has an unexpected location'
    [[ "$keg" == */Cellar/"${package_formula:t}"/* && "${keg:h:t}" == "${package_formula:t}" ]] || return 1
    REPLY='Homebrew did not report the available version'
    metadata=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" info --json=v2 --formula "$package_formula") || return 1
    available=$(build_option_json - formulae.0.versions.stable string <<< "$metadata") &&
        revision=$(build_option_json - formulae.0.revision integer <<< "$metadata") &&
        [[ "$available" =~ '^[0-9A-Za-z][0-9A-Za-z.+_-]*$' && "$revision" == <-> ]] || return 1
    (( revision == 0 )) || available+="_$revision"
    REPLY="the formula changed without a newer version than ${keg:t}"
    [[ "$available" != "${keg:t}" &&
       "$(build_option_json - formulae.0.outdated bool <<< "$metadata")" == true ]] || return 1
    REPLY="version $available is already in the Homebrew Cellar"
    [[ ! -e "${keg:h}/$available" && ! -L "${keg:h}/$available" ]] || return 1
    REPLY='the installed renderer or presenter could not be verified'
    retained_digest=$(update_package_digest "$keg") || return 1
    retained_keg="$keg"
}

# 'brew cleanup' leaves a keg alone while a path listed in its .keepme file
# exists. Other checkouts can have their own references there, so only append.
retained_keg_protected() {
    local keepme="$retained_keg/.keepme" reference="$project_root/config/desktop-v2.scene"
    [[ -e "$reference" && -f "$keepme" && ! -L "$keepme" && -r "$keepme" ]] &&
        LC_ALL=C grep -Fxq -- "$reference" "$keepme"
}

# Runs before the launcher or Homebrew changes anything. The reference is true
# whether or not the upgrade succeeds, so a failure never has to remove it.
protect_retained_keg() {
    local keepme="$retained_keg/.keepme" reference="$project_root/config/desktop-v2.scene"
    local separator='' descriptor
    [[ -n "$retained_keg" ]] || return 0
    REPLY="this checkout's path cannot be listed in $keepme"
    # Homebrew reads one path per line and strips surrounding whitespace.
    [[ "$reference" != *[[:cntrl:]]* ]] || return 1
    if [[ -e "$keepme" || -L "$keepme" ]]; then
        REPLY="$keepme is not a readable regular text file; review it before retrying"
        [[ -f "$keepme" && ! -L "$keepme" && -r "$keepme" ]] &&
            LC_ALL=C tr -d '\000' < "$keepme" | cmp -s - "$keepme" &&
            iconv -f UTF-8 -t UTF-8 "$keepme" >/dev/null 2>&1 || return 1
        retained_keg_protected && return 0
        [[ ! -s "$keepme" || -z "$(tail -c 1 "$keepme")" ]] || separator=$'\n'
    fi
    REPLY="$keepme could not be written, so 'brew cleanup' could remove the old renderer"
    zmodload zsh/system &&
        sysopen -a -o creat,nofollow -m 644 -u descriptor "$keepme" 2>/dev/null || return 1
    print -rn -u $descriptor -- "$separator$reference"$'\n' || { exec {descriptor}>&-; return 1; }
    exec {descriptor}>&-
    retained_keg_protected
}

# After a failure Homebrew may already have linked the new version.
retained_keg_outcome() {
    REPLY=''
    [[ -n "$retained_keg" ]] || return 0
    REPLY=" The selected scene was not changed. Its renderer is kept at $retained_keg."
    [[ "${prefix:A}" == "$retained_keg" ]] ||
        REPLY+=" Homebrew no longer links that version; see Homebrew updates with a selected scene in docs/management.md."
}

rebuild_updated_formula() {
    if [[ -n "$retained_keg" ]]; then
        # Unlike reinstall, upgrade never moves or replaces the old keg.
        HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_CLEANUP=1 "$brew_bin" upgrade --formula \
            --build-from-source "$package_formula"
    else
        HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" reinstall --formula --build-from-source \
            "$package_formula" "${build_options[@]}"
    fi
}

# Before rebuilding a reduced-codec package in active use, catch incompatible
# maps while the old renderer and checkout are still present. A separately
# configured renderer is not the package Homebrew is about to replace.
preflight_update_desktop_codecs() (
    local package="${1:A}/bin/xplanet"
    [[ -f "$project_root/config/xp.def" && -f "$project_root/config/xp.conf" ]] || return 0
    local -a desktop_args
    desktop_command
    [[ "$XPLANET_BIN" -ef "$package" ]] || return 0
    desktop_renderer_report=$(LC_ALL=C "$package" -version 2>/dev/null) || return 0
    # Historical packages can report available codecs without supporting the
    # JSON validator. Use the managed package boundary, not a version string
    # or an arbitrary validation failure, to defer only the legacy check.
    if ! desktop_report_has_frame_pipe; then
        print -- 'Legacy renderer: checking map formats with the rebuilt renderer before desktop restart or start.'
        if (( ${build_options[(Ie)--without-jpeg-turbo]} )); then
            print -- 'Stock Earth and supplied cloud images need JPEG; configure compatible textures before starting the desktop.'
        fi
        return 0
    fi
    if desktop_needs_map_codec_check; then
        desktop_map_codec_check "$package" "$project_root" "${desktop_args[@]}" ||
            fail "$REPLY; the launcher and renderer were not replaced"
    fi
)

update_tap_formula() {
    local brew_bin git_bin tap_root prefix receipt formula_path installed_path
    local installed_commit installed_blob current_blob installed_rel current_rel
    local installed_tap tap_dirty running_before
    local retained_keg='' retained_digest=''
    local rebuild_started=false rollback_uncertain=false rollback_detail rollback_python
    brew_bin=$(command -v brew) || fail "Homebrew is unavailable; the launcher checkout was not advanced"
    [[ "$brew_bin" == /* && -x "$brew_bin" ]] || fail "Homebrew must be an executable on PATH"
    git_bin=$(command -v git) || fail "Git is required to compare the installed Xplanet formula"
    [[ -x /usr/bin/plutil ]] || fail "macOS plutil is required to read the installed Xplanet receipt"
    if [[ "$package_binary" == xplanet2 ]]; then
        print -- "Checking the $package_formula Homebrew formula..."
    else
        print -- "Checking the blogabe/xplanet Homebrew formula..."
    fi
    "$brew_bin" update || fail "Homebrew could not update its taps; the launcher checkout was not advanced"
    tap_root=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --repository blogabe/xplanet) ||
        fail "the blogabe/xplanet tap is unavailable"
    if [[ "$package_formula" == blogabe/xplanet/xplanet2-cspice && "$tap_root" == /* &&
          -f "$tap_root/xplanet2.rb" && ! -e "$tap_root/xplanet2-cspice.rb" &&
          ! -e "$tap_root/Formula/xplanet2-cspice.rb" && ! -e "$tap_root/HomebrewFormula/xplanet2-cspice.rb" ]]; then
        fail "xplanet2-cspice is retired on this tap. Follow Switch Homebrew variants in docs/management.md to use xplanet2. No renderer or launcher checkout was changed."
    fi
    prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix --installed "$package_formula") ||
        fail "the tap's Xplanet formula is not installed; use install"
    formula_path=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" formula "$package_formula") ||
        fail "the tap's Xplanet formula is unavailable"
    [[ "$tap_root" == /* && -d "$tap_root" && "$prefix" == /* &&
       "$formula_path" == "$tap_root/"* ]] || fail "Homebrew returned an unexpected tap or formula path"
    receipt="$prefix/INSTALL_RECEIPT.json"
    [[ -f "$receipt" ]] || fail "installed Xplanet has no Homebrew receipt; cannot verify its build"
    installed_tap=$(/usr/bin/plutil -extract source.tap raw -o - "$receipt") ||
        fail "installed Xplanet receipt has no tap identity"
    [[ "$installed_tap" == blogabe/xplanet ]] ||
        fail "installed Xplanet came from $installed_tap, not blogabe/xplanet; refusing to switch formula"
    installed_path=$(/usr/bin/plutil -extract source.path raw -o - "$receipt") ||
        fail "installed Xplanet receipt has no formula path"
    installed_commit=$(/usr/bin/plutil -extract source.tap_git_head raw -o - "$receipt") ||
        fail "installed Xplanet receipt has no tap commit; review its build options and reinstall manually"
    [[ "$installed_path" == "$tap_root/"* &&
       "$installed_commit" =~ '^[0-9a-f]{40,64}$' ]] ||
        fail "installed Xplanet formula provenance is not verifiable"
    installed_rel="${installed_path#$tap_root/}"
    current_rel="${formula_path#$tap_root/}"
    [[ "$installed_rel" == "$package_file" || "$installed_rel" == "Formula/$package_file" ]] ||
        fail "installed Xplanet receipt names an unexpected formula file"
    [[ "$current_rel" == "$package_file" || "$current_rel" == "Formula/$package_file" ]] ||
        fail "the tap names an unexpected Xplanet formula file"
    tap_dirty=$("$git_bin" -C "$tap_root" status --porcelain=v1 -- "$current_rel") ||
        fail "could not inspect the tap formula checkout"
    [[ -z "$tap_dirty" ]] ||
        fail "the tap formula has local changes; refusing to reinstall from an uncommitted recipe"
    # Tap HEAD can advance for unrelated commits; compare the committed formula bytes.
    installed_blob=$("$git_bin" -C "$tap_root" rev-parse --verify "$installed_commit:$installed_rel") ||
        fail "installed Xplanet formula commit is unavailable; review its build options and reinstall manually"
    current_blob=$("$git_bin" -C "$tap_root" rev-parse --verify "HEAD:$current_rel") ||
        fail "current tap formula is not committed; cannot compare recipes"
    if [[ "$package_binary" == xplanet2 ]]; then
        v2_homebrew_package_layout "$prefix" ||
            fail "the xplanet2 keg is missing its private renderer or presenter layout"
        local XPLANET_V2_MANAGED_BIN="$prefix/bin/$package_binary" V2_POLICY_BIN
        v2_load_policy
    fi
    local receipt_digest
    receipt_digest=$(shasum -a 256 "$receipt") || fail "could not snapshot the installed build choices"
    local build_options_changed=false build_png_migration=false allow_png_migration=true
    local formula_rebuild=false
    [[ "$installed_blob" == "$current_blob" ]] || formula_rebuild=true
    local -a build_options
    if [[ "$installed_blob" == "$current_blob" ]]; then
        choose_build_options update "$receipt" --keep-options || return $?
    else
        choose_build_options update "$receipt" "$@" || return $?
    fi
    [[ "$(shasum -a 256 "$receipt")" == "$receipt_digest" ]] ||
        fail "the installed build changed during review; run update again"
    # Pin the reviewed recipe across the interactive choice screen.
    [[ "$("$git_bin" -C "$tap_root" rev-parse --verify "HEAD:$current_rel")" == "$current_blob" &&
       -z "$("$git_bin" -C "$tap_root" status --porcelain=v1 -- "$current_rel")" ]] ||
        fail "the tap formula changed during review; run update again"
    if [[ "$formula_rebuild" == false && "$build_options_changed" == false ]]; then
        if [[ "$update_target" != "$update_starting_head" || -n "$rollback_start" ]]; then
            resolve_desktop_layer_helper "$prefix/bin/$package_binary" ||
                fail "$REPLY; the launcher checkout was not advanced"
        fi
        advance_update_repository
        if [[ -n "$rollback_start" ]]; then
            rm -f -- "$update_recovery" || fail "could not clear the verified update record"
        fi
        print -- "Xplanet tap formula unchanged; no reinstall needed."
        return 0
    fi
    guard_update_scene_selection
    if (( ${build_options[(Ie)--without-jpeg-turbo]} || ${build_options[(Ie)--without-giflib]} ||
          ${build_options[(Ie)--without-libtiff]} )); then
        preflight_update_desktop_codecs "$prefix" || return $?
    fi
    running_before=$(desktop_status) ||
        fail "could not inspect this user's Xplanet desktop before reinstall"
    guard_update_scene_selection
    if [[ -n "$rollback_start" || "$update_target" != "$update_starting_head" ]]; then
        # Resolve before advancing or rebuilding. The configured interpreter
        # already exists on a normal install; bare checkouts can use Python 3.
        rollback_python=$("$script_dir/run-totalmarker" --python-path 2>/dev/null) ||
            rollback_python=$(command -v python3) ||
            fail "Python 3 is required for protected update rollback; the launcher was not advanced"
        [[ "$rollback_python" == /* && -x "$rollback_python" ]] &&
            "$rollback_python" -I -S -B -c 'import subprocess' ||
            fail "Python 3 cannot start the protected rollback worker; the launcher was not advanced"
    fi
    setopt localtraps
    trap 'interrupted_update_rebuild INT 130' INT
    trap 'interrupted_update_rebuild HUP 129' HUP
    trap 'interrupted_update_rebuild TERM 143' TERM
    protect_retained_keg ||
        fail "the renderer selected with your Configurator scene could not be protected: $REPLY. The selection, launcher, and renderer were not changed."
    if [[ -z "$rollback_start" && "$update_target" != "$update_starting_head" ]]; then
        rollback_start=$update_starting_head
        rollback_target=$update_target
        rollback_package=$(update_package_digest "$prefix") || rollback_package=unavailable
        if [[ "$package_binary" == xplanet2 ]]; then
            write_update_record "$update_recovery" 2 "$update_branch" "$rollback_start" \
                "$rollback_target" "$rollback_package" "$package_formula" ||
                fail "could not save the launcher rollback point"
        else
            write_update_record "$update_recovery" 1 "$update_branch" "$rollback_start" \
                "$rollback_target" "$rollback_package" || fail "could not save the launcher rollback point"
        fi
    fi
    advance_update_repository
    print -- "Xplanet tap formula changed; rebuilding from source with installed options."
    rebuild_started=true
    if ! rebuild_updated_formula; then
        if recover_update_rebuild; then
            fail "Xplanet formula reinstall failed; restored the previous launcher and verified the previous renderer is intact"
        fi
        retained_keg_outcome
        fail "Xplanet formula reinstall failed; $rollback_detail. Check the launcher and Homebrew before restarting.$REPLY"
    fi
    verify_updated_package || fail "$REPLY"
    clear_verified_update_record || fail "could not clear the verified update record"
    trap - INT HUP TERM
    print -- "Xplanet tap formula and build options verified."
    if [[ -n "$retained_keg" ]]; then
        print -- "The selected Configurator scene and its receipt were not changed. The previous renderer is kept at $retained_keg."
        [[ -z "$running_before" ]] ||
            print -- "The desktop was not restarted; it keeps the renderer it started with."
        print -- "To move to the new renderer, run './scripts/xplanet.sh config', open the scene, choose Review desktop Apply, and then run './scripts/xplanet.sh restart'. Until you apply it, a stopped desktop will not start."
        return 0
    fi
    if [[ -n "$running_before" ]]; then
        print -- "Restarting the running Xplanet display with the updated formula..."
        restart_xplanet || fail "Xplanet was reinstalled, but the display could not be restarted"
    fi
}

clear_verified_update_record() {
    [[ -z "$rollback_start" ]] || rm -f -- "$update_recovery"
}

verify_updated_package() {
    local refreshed_prefix refreshed_receipt refreshed_commit refreshed_blob
    refreshed_prefix=$(HOMEBREW_NO_AUTO_UPDATE=1 "$brew_bin" --prefix --installed "$package_formula") ||
        { REPLY="Xplanet reinstall returned success, but no installed formula was found"; return 1; }
    if [[ "$package_binary" == xplanet2 && "$refreshed_prefix" != "$prefix" ]]; then
        REPLY="Homebrew changed the previously bound xplanet2 prefix; rerun setup before restarting"
        return 1
    fi
    refreshed_receipt="$refreshed_prefix/INSTALL_RECEIPT.json"
    [[ -f "$refreshed_receipt" ]] ||
        { REPLY="Xplanet reinstall returned success without an installed receipt"; return 1; }
    [[ "$(/usr/bin/plutil -extract source.tap raw -o - "$refreshed_receipt")" == blogabe/xplanet ]] ||
        { REPLY="Xplanet reinstall did not retain the blogabe/xplanet tap"; return 1; }
    if [[ "$package_binary" == xplanet2 &&
          "$(/usr/bin/plutil -extract source.path raw -o - "$refreshed_receipt")" != "$formula_path" ]]; then
        REPLY="Xplanet reinstall receipt names a different formula; no automatic restart was attempted"
        return 1
    fi
    refreshed_commit=$(/usr/bin/plutil -extract source.tap_git_head raw -o - "$refreshed_receipt") ||
        { REPLY="Xplanet reinstall did not record tap provenance"; return 1; }
    refreshed_blob=$("$git_bin" -C "$tap_root" rev-parse --verify "$refreshed_commit:$current_rel") ||
        { REPLY="Xplanet reinstall provenance cannot be verified"; return 1; }
    [[ "$refreshed_blob" == "$current_blob" ]] ||
        { REPLY="Xplanet reinstall did not record the updated formula; check Homebrew before retrying"; return 1; }
    if [[ -n "$retained_keg" && "$(update_package_digest "$retained_keg")" != "$retained_digest" ]]; then
        REPLY="the new renderer was installed, but the previous one at $retained_keg changed or no longer runs; no automatic restart was attempted"
        return 1
    fi
    if [[ -n "$retained_keg" ]] && ! retained_keg_protected; then
        REPLY="the new renderer was installed, but $retained_keg/.keepme no longer protects the previous one from 'brew cleanup'; no automatic restart was attempted"
        return 1
    fi
    verify_build_options "$refreshed_receipt" || { REPLY="Xplanet rebuild options could not be verified; no automatic restart was attempted"; return 1; }
    if [[ "$package_binary" == xplanet2 ]] && ! v2_homebrew_package_layout "$refreshed_prefix"; then
        REPLY="the rebuilt xplanet2 private renderer or presenter layout is missing; no automatic restart was attempted"
        return 1
    fi
    resolve_desktop_layer_helper "$refreshed_prefix/bin/$package_binary" ||
        { REPLY="$REPLY; no automatic restart was attempted"; return 1; }
    if [[ "$build_png_migration" == true ]] && ! desktop_report_has_codec PNG; then
        { REPLY="the rebuilt renderer did not report mandatory PNG support; no automatic restart was attempted"; return 1; }
    fi
    return 0
}

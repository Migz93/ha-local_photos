#!/usr/bin/env bash

# script/.lib/symlinks.sh: Report a checkout that holds plain files where the repository has symlinks
#
# Git without symlink support writes each link's target into a text file and git status stays clean, so nothing else
# notices. The links are read from the index, which covers one a project adds itself. Only a file that holds nothing
# but its target is reported: the repair deletes it, and one replaced on purpose must survive that.
#
# Usage:
#   source script/.lib/symlinks.sh
#   report_missing_symlinks   # from the repository root; prints nothing when every link is one, always returns 0

report_missing_symlinks() {
    local entry metadata mode blob stage link parent root placeholders=()
    while IFS= read -r -d '' entry; do
        metadata=${entry%%$'\t'*}
        link=${entry#*$'\t'}
        IFS=' ' read -r mode blob stage <<<"$metadata"
        [[ $mode == 120000 && $stage == 0 ]] || continue
        parent=$link
        while [[ $parent == */* ]]; do
            parent=${parent%/*}
            [[ ! -L $parent ]] || continue 2
        done
        if [[ -f $link && ! -L $link && $(git hash-object --no-filters -- "$link") == "$blob" ]]; then
            placeholders+=("$(printf '%q' "$link")")
        fi
    done < <(git ls-files --stage -z 2>/dev/null)
    if ((${#placeholders[@]})); then
        printf -v root '%q' "$(pwd -P)"
        echo "This checkout has no symlinks: ${placeholders[*]} should be links and are plain files, so skills," \
            "path-scoped rules and whatever else reads them are missing. Agents: tell the developer. Repair (on Windows, turn on Developer Mode first):" \
            "git -C $root config core.symlinks true && git -C $root checkout-index --force -- ${placeholders[*]}"
    fi
}

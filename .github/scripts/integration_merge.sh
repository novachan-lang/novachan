#!/usr/bin/env bash
# Build the integration branch: master plus every worker branch, merged (owner, 2026-12-21:
# "test all the phase work combined, not only separately"). Never merged to master.
#
#   .github/scripts/integration_merge.sh [branch ...]
#
# Default branches: every recent claude/* branch not contained in master or in another one. Writes a report to $REPORT (and to the GitHub
# job summary when run in Actions). Exit status: 0 all merged, 1 a branch conflicted (the
# others are still merged and tested, the conflicting one is left out and the report names the
# pair it clashes with). Tracker files every worker edits (COORDINATION.md, EXECUTION_STATE.md,
# ROADMAP.md, the correctness MANIFEST) merge as a union here, so only real code conflicts are reported.
set -uo pipefail
BRANCHES=("$@")
if [ ${#BRANCHES[@]} -eq 0 ]; then
    # Default: every claude/* work branch with a commit in the last 3 days that is not already in
    # master or in another such branch (workers move to new branch names; a fixed list goes stale).
    git fetch -q origin '+refs/heads/claude/*:refs/remotes/origin/claude/*' 2>/dev/null
    git fetch -q origin '+refs/heads/master:refs/remotes/origin/master' 2>/dev/null
    since=$(( $(date +%s) - 3 * 86400 ))
    cand=()
    for r in $(git for-each-ref --format='%(refname:short)' refs/remotes/origin/claude/); do
        b="${r#origin/}"
        [ "$b" = "claude/integration" ] && continue
        [ "$(git log -1 --format=%ct "$r")" -ge "$since" ] || continue
        git merge-base --is-ancestor "$r" origin/master && continue
        cand+=("$b")
    done
    for b in "${cand[@]}"; do
        inside=0
        for o in "${cand[@]}"; do
            [ "$o" = "$b" ] && continue
            if git merge-base --is-ancestor "origin/$b" "origin/$o"; then inside=1; break; fi
        done
        [ $inside = 0 ] && BRANCHES+=("$b")
    done
fi
REPORT="${REPORT:-integration_report.md}"
git config user.name > /dev/null || git config user.name "NOVA integration"
git config user.email > /dev/null || git config user.email "integration@users.noreply.github.com"
mkdir -p "$(git rev-parse --git-dir)/info"
# Seeds (bootstrap IR) conflict whenever two branches regenerate them; any of them bootstraps the
# merged source, so keep the first side's copy (CI's fresh-seeds job rebuilds them from source).
# The correctness MANIFEST is a list every worker appends rows to, so it merges as a union too.
# info/attributes is read from the common git dir (a worktree has its own --git-dir).
mkdir -p "$(git rev-parse --git-common-dir)/info"
printf 'COORDINATION.md merge=union\nNOVA_DESIGN/EXECUTION_STATE.md merge=union\nNOVA_DESIGN/ROADMAP.md merge=union\nnova-compiler/test_programs/correctness/MANIFEST.txt merge=union\nnova-compiler/compiler/nova_compiler_*.ll merge=keepfirst\n' \
    > "$(git rev-parse --git-common-dir)/info/attributes"
git config merge.keepfirst.name "keep the first side"
git config merge.keepfirst.driver true
refspecs=("+refs/heads/master:refs/remotes/origin/master")
for b in "${BRANCHES[@]}"; do refspecs+=("+refs/heads/$b:refs/remotes/origin/$b"); done
for r in "${refspecs[@]}"; do git fetch -q origin "$r" 2>/dev/null; done
git checkout -q -B integration origin/master
merged=(); failed=0
{ echo "## Integration of master $(git rev-parse --short origin/master) with ${#BRANCHES[@]} work branches"; echo; } > "$REPORT"
for b in "${BRANCHES[@]}"; do
    if ! git rev-parse -q --verify "origin/$b" > /dev/null; then
        echo "- $b: no such branch, skipped" >> "$REPORT"; continue
    fi
    if git merge-base --is-ancestor "origin/$b" HEAD; then
        echo "- $b $(git rev-parse --short "origin/$b"): already in master" >> "$REPORT"; continue
    fi
    if git merge -q --no-ff --no-edit -m "integration: merge $b" "origin/$b" > /dev/null 2>&1; then
        merged+=("$b"); echo "- $b $(git rev-parse --short "origin/$b"): merged" >> "$REPORT"; continue
    fi
    files=$(git diff --name-only --diff-filter=U | tr '\n' ' ')
    git merge --abort
    failed=1
    # Which branch does it clash with: master alone, or one merged before it?
    who=""
    git checkout -q -B _probe origin/master
    if ! git merge -q --no-ff --no-edit "origin/$b" > /dev/null 2>&1; then
        git merge --abort; who="master itself (rebase $b)"
    else
        for m in "${merged[@]}"; do
            git checkout -q -B _probe origin/master
            git merge -q --no-ff --no-edit "origin/$m" > /dev/null 2>&1 || { git merge --abort; continue; }
            if ! git merge -q --no-ff --no-edit "origin/$b" > /dev/null 2>&1; then
                git merge --abort; who="${who:+$who, }$m"
            fi
        done
    fi
    git checkout -q integration
    git branch -q -D _probe 2>/dev/null
    echo "- **$b $(git rev-parse --short "origin/$b"): CONFLICT** with ${who:-the combination of earlier branches} in: $files (left out of this run)" >> "$REPORT"
done
echo >> "$REPORT"
echo "Integration head: $(git rev-parse --short HEAD) (merged: ${merged[*]:-none})" >> "$REPORT"
cat "$REPORT"
[ -n "${GITHUB_STEP_SUMMARY:-}" ] && cat "$REPORT" >> "$GITHUB_STEP_SUMMARY"
exit $failed

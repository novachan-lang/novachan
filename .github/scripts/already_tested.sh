#!/usr/bin/env bash
# Skip a master run whose code already passed. A worker merges by fast-forwarding master to a
# branch whose run of this same workflow is green, so the master run would test the same code a
# second time and hold scarce runners (macOS above all) from the other workers' queued runs.
# Writes tested=true to $GITHUB_OUTPUT when a successful run of this workflow (any branch) was on a
# commit whose code matches this one: every top-level entry identical except docs (*.md files,
# NOVA_DESIGN/, docs/, site/, LICENSE, NOTICE -- the same paths the push trigger ignores).
# Anything else -- not a push to master, an API error, no match -- writes tested=false, so the
# full run happens. Env: REPO, SHA, WF (workflow file name), EVENT, REF, GH_TOKEN.
set -uo pipefail
out="${GITHUB_OUTPUT:-/dev/stdout}"
no() { echo "tested=false" >> "$out"; exit 0; }
[ "${EVENT:-}" = "push" ] && [ "${REF:-}" = "refs/heads/master" ] || no
sig() {
    local t
    t=$(gh api "repos/$REPO/commits/$1" --jq .commit.tree.sha) || return 1
    gh api "repos/$REPO/git/trees/$t" --jq '.tree[] | select((.path | test("\\.md$") | not) and .path != "NOVA_DESIGN" and .path != "docs" and .path != "site" and .path != "LICENSE" and .path != "NOTICE") | .path + " " + .sha' | sort
}
mine=$(sig "$SHA") || no
[ -n "$mine" ] || no
runs=$(gh api "repos/$REPO/actions/workflows/$WF/runs?status=success&per_page=30" --jq ".workflow_runs[] | select(.head_sha != \"$SHA\") | .head_sha + \" \" + .html_url") || no
while read -r s url; do
    [ -n "$s" ] || continue
    if [ "$(sig "$s")" = "$mine" ]; then
        echo "The same code already passed this workflow: $url (commit $s). Nothing to run again." | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
        echo "tested=true" >> "$out"
        exit 0
    fi
done <<< "$runs"
no

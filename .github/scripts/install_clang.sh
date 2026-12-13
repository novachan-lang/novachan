#!/bin/bash
# Installs clang and lld on an Ubuntu runner. Shared by every workflow so the steps cannot drift.
#
# `apt-get update` fails the whole command when ANY configured source fails, including third-party
# sources the runner image ships with. On 2026-12-13 packages.microsoft.com answered 403 for its
# Ubuntu 26.04 list and a test shard went red without running a single test. The Ubuntu sources
# still update in that case, so an update error is reported and tolerated; `apt-get install` then
# fails loudly if clang or lld really cannot be installed, so nothing is hidden.
set -uo pipefail
ok=0
for attempt in 1 2 3; do
    if sudo apt-get update -qq -o Acquire::Retries=3; then ok=1; break; fi
    echo "::warning title=apt-get update::attempt $attempt reported an error (a third-party source may be down)"
    sleep 5
done
[ "$ok" = 1 ] || echo "::warning title=apt-get update::continuing with the sources that did update"
sudo apt-get install -y clang lld || { echo "::error title=install clang::apt-get install clang lld failed"; exit 1; }
clang --version | head -1

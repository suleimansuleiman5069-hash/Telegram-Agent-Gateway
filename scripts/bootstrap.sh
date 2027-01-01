#!/usr/bin/env sh
set -eu
git submodule sync --recursive
git submodule update --init --recursive
printf '%s\n' "Pinned Telegram and Mini App upstream repositories are ready."

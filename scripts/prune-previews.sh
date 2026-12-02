#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Vector Informatik GmbH
#
# SPDX-License-Identifier: MIT

# Deletes the docs/pr-N branches of origin whose pull request in the source
# repository is closed, merged or not. Run it before assembling the site, so
# the preview disappears with the next deploy.
#
# usage: scripts/prune-previews.sh <owner/repo> [--dry-run]
# Needs gh with read access to the source repository's pull requests
# (GH_TOKEN), and push access to origin unless --dry-run.
set -euo pipefail

source_repo="$1"
dry_run="${2:-}"

preview_refs="$(git ls-remote --heads origin 'refs/heads/docs/pr-*' | cut -f2)"

for ref in $preview_refs; do
  branch="${ref#refs/heads/}"
  number="${branch#docs/pr-}"
  if ! [[ "$number" =~ ^[0-9]+$ ]]; then
    echo "skipping $branch: not docs/pr-<number>"
    continue
  fi

  if ! state="$(gh api "repos/$source_repo/pulls/$number" --jq .state)"; then
    echo "::warning::can't read $source_repo#$number, keeping $branch"
    continue
  fi
  if [ "$state" != "closed" ]; then
    echo "keeping $branch: $source_repo#$number is $state"
    continue
  fi

  if [ "$dry_run" = "--dry-run" ]; then
    echo "would delete $branch: $source_repo#$number is closed"
  else
    git push --quiet origin --delete "$branch"
    echo "deleted $branch: $source_repo#$number is closed"
  fi
done

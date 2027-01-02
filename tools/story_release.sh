#!/usr/bin/env bash
# Puts the files of a true-story run into the draft release "story-<number>", which only the repository's owner can see.
set -euo pipefail
number=$1 tag="story-$1" notes=$(mktemp)
[ -f work/story.json ] || exit 0      # no script, nothing to keep
title=$(python3 -c 'import json; print(json.load(open("work/story.json"))["story"]["title"][:90])')
if [ -d work/give ] && [ -f work/give/UPLOAD-DETAILS.txt ]; then state="READY"; else state="NOT FINISHED"; fi
name="Video $number - $state - $title"
(cd work && zip -q -r -1 ../work.zip story.json pictures voice thumb_*.jpg 2>/dev/null) || true
{ cat work/message.md 2>/dev/null || echo "The run broke. Open it to see why: $RUN_URL"
  printf '\n\nVideo number: **%s**. Do not press "Publish release": this page is private only while it is a draft.\n' "$number"
  echo 'The file work.zip is only for the robot.'; } > "$notes"
files=(work.zip)
[ "$state" = READY ] && files+=(work/give/*)
if gh release view "$tag" > /dev/null 2>&1; then
  gh release edit "$tag" --draft --title "$name" --notes-file "$notes" > /dev/null
else
  gh release create "$tag" --draft --title "$name" --notes-file "$notes" > /dev/null
fi
gh release upload "$tag" "${files[@]}" --clobber
if [ "$state" = READY ]; then     # a fixed video may have a new name: only now take the old files away
  keep=" $(printf '%s\n' "${files[@]}" | xargs -n1 basename | tr '\n' ' ')"
  gh release view "$tag" --json assets --jq '.assets[].name' | while read -r f; do
    case "$keep" in *" $f "*) ;; *) gh release delete-asset "$tag" "$f" --yes ;; esac
  done
fi
echo "Saved as draft release $tag ($state)"
{ printf '\n\n---\n**Your files:** open [Releases](%s) and tap **Video %s**.\n' "$GITHUB_SERVER_URL/$GH_REPO/releases" "$number"; } >> work/message.md

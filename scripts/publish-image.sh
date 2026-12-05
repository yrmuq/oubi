#!/usr/bin/env bash
set -euo pipefail

repository=${GITHUB_REPOSITORY:?}
channel=${CHANNEL:?}
image=${IMAGE:?}

branch_head() {
    git ls-remote --exit-code --heads origin "refs/heads/$1" | cut -f 1
}

lookup_digest() {
    local result digest
    if result=$(docker buildx imagetools inspect "$1" 2>&1); then
        digest=$(awk '$1 == "Digest:" {print $2; exit}' <<<"$result")
        if [[ $digest =~ ^sha256:[[:xdigit:]]{64}$ ]]; then
            printf '%s\n' "$digest"
            return
        fi
    elif grep -Eiq 'manifest unknown|name unknown|not found' <<<"$result"; then
        return 1
    fi
    printf '%s\n' "$result" >&2
    return 2
}

make_release_commit() {
    local version=$1 release_date
    release_date=$(git show -s --format=%cI HEAD)
    git config user.name 'github-actions[bot]'
    git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
    printf '%s\n' "$version" > VERSION
    git add VERSION
    GIT_AUTHOR_DATE=$release_date GIT_COMMITTER_DATE=$release_date \
        git commit -m "Add version $version" -m '[release]' >&2
}

weekly_record() {
    [[ $CUTOFF =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]
    printf 'ci/deps-release/%s' "$CUTOFF"
}

prepare() {
    local base source version ref available tag candidate status dev_parent extra_parent parents digest oubi_ref="" tpm_ref=""
    local -a candidates=() registry_versions=()
    base=$(git rev-parse HEAD)
    source=$base
    version=$(tr -d '[:space:]' < VERSION)

    case $channel in
        dev)
            ref=$(branch_head dev)
            [[ $ref == "$base" ]] || return 0
            candidates=("sha-$source")
            ;;
        stable)
            [[ $GITHUB_REF == refs/heads/main && $base == "$GITHUB_SHA" ]]
            parents=$(git show -s --format=%P "$base")
            read -r _ dev_parent extra_parent <<<"$parents"
            if [[ -z $dev_parent || -n $extra_parent ]]; then
                echo "Stable publication requires a dev merge on main." >&2
                return 1
            fi
            git fetch origin dev
            git merge-base --is-ancestor "$dev_parent" FETCH_HEAD || {
                echo "The merged commit must belong to dev." >&2
                return 1
            }
            version=$(sh scripts/bump-version.sh stable VERSION)
            bash scripts/verify-release-scan.sh "$dev_parent"
            make_release_commit "$version"
            source=$(git rev-parse HEAD)
            ref=$(branch_head main)
            [[ $ref == "$base" || $ref == "$source" ]]
            if [[ $ref == "$base" ]]; then
                if git ls-remote --exit-code --heads origin refs/heads/deps >/dev/null; then
                    git fetch origin deps
                    git merge-base --is-ancestor FETCH_HEAD "$base" || {
                        echo "Merge the pending deps changes into dev and test before publishing." >&2
                        return 1
                    }
                elif [[ $? -ne 2 ]]; then
                    return 1
                fi
            fi
            candidates=("sha-$source")
            ;;
        deps)
            local record recorded_source recorded_versions
            record=$(weekly_record)
            git fetch origin --tags
            if git show-ref --verify --quiet "refs/tags/ci/deps-published/$CUTOFF"; then
                return 0
            fi
            if git show-ref --verify --quiet "refs/tags/$record"; then
                recorded_source=$(git rev-parse "$record^{commit}")
                [[ $recorded_source == "$source" ]]
                version=$(git for-each-ref --format='%(contents:subject)' "refs/tags/$record")
                if gh release view "v$version" --json isPrerelease,isDraft \
                    --jq '.isPrerelease and (.isDraft | not)' | grep -qx true; then
                    return 0
                fi
            else
                available=$(gh api --paginate "/users/${repository%/*}/packages/container/${repository#*/}/versions" --jq '.[].metadata.container.tags[]')
                recorded_versions=$(git for-each-ref --format='%(contents:subject)' 'refs/tags/ci/deps-release')
                mapfile -t registry_versions <<<"$available"$'\n'"$recorded_versions"
                version=$(sh scripts/bump-version.sh prerelease VERSION "${registry_versions[@]}")
            fi
            candidates=("$version")
            ;;
        *) echo "Unknown publication channel: $channel" >&2; return 1 ;;
    esac

    [[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
    for tag in "${candidates[@]}"; do
        for candidate in "$tag" "tpm-$tag"; do
            if digest=$(lookup_digest "$image:$candidate"); then
                if [[ $candidate == "$tag" ]]; then
                    oubi_ref="$image@$digest"
                else
                    tpm_ref="$image@$digest"
                fi
                continue
            else
                status=$?
                [[ $status -eq 1 ]] || return "$status"
            fi
        done
    done
    {
        printf 'version=%s\nsource=%s\noubi_ref=%s\ntpm_ref=%s\n' "$version" "$source" "$oubi_ref" "$tpm_ref"
        printf 'labels<<EOF\n'
        printf 'org.opencontainers.image.source=https://github.com/%s\n' "$repository"
        printf 'org.opencontainers.image.revision=%s\n' "$source"
        printf 'org.opencontainers.image.version=%s\n' "$version"
        printf 'org.opencontainers.image.licenses=GPL-3.0-only\nEOF\n'
    } >> "$GITHUB_OUTPUT"
}

pull_public() {
    local ref=$1 config attempt
    config=$(mktemp -d)
    for attempt in {1..6}; do
        if docker --config "$config" pull --platform linux/amd64 "$ref"; then
            rmdir "$config"
            return
        fi
        if ((attempt < 6)); then
            sleep 10
        fi
    done
    rm -rf "$config"
    return 1
}

verify_image() {
    local ref=$1 source=$2 version=$3
    pull_public "$ref"
    docker image inspect "$ref" | jq -e \
        --arg source "$source" --arg version "$version" --arg repo "https://github.com/$repository" \
        '.[0] | .Os == "linux" and .Architecture == "amd64" and
         .Config.Labels["org.opencontainers.image.source"] == $repo and
         .Config.Labels["org.opencontainers.image.revision"] == $source and
         .Config.Labels["org.opencontainers.image.version"] == $version and
         .Config.Labels["org.opencontainers.image.licenses"] == "GPL-3.0-only"' >/dev/null
}

wait_digest() {
    local ref=$1 expected=${2:-} actual attempt status
    for attempt in {1..6}; do
        if actual=$(lookup_digest "$ref"); then
            if [[ -z $expected || $actual == "$expected" ]]; then
                printf '%s\n' "$actual"
                return
            fi
        else
            status=$?
            [[ $status -eq 1 ]] || return "$status"
        fi
        if ((attempt < 6)); then
            sleep 10
        fi
    done
    printf 'Expected manifest did not appear for %s\n' "$ref" >&2
    return 1
}

promote() {
    local alias=$1 digest=$2 current status
    if current=$(lookup_digest "$image:$alias"); then
        if [[ $current == "$digest" ]]; then
            return 0
        fi
        if [[ $alias == "$RELEASE_VERSION" || $alias == "tpm-$RELEASE_VERSION" ]]; then
            printf 'The version tag %s already points to a different digest.\n' "$alias" >&2
            return 1
        fi
    else
        status=$?
        [[ $status -eq 1 ]] || return "$status"
    fi
    docker buildx imagetools create --prefer-index=false -t "$image:$alias" "$image@$digest"
    wait_digest "$image:$alias" "$digest" >/dev/null
}

write_dev_draft() {
    local source=$1 notes=$2 releases="repos/$repository/releases" title='Development build'
    local drafts id draft response attempt
    # GitHub can replace a draft's requested tag name with an untagged-* placeholder.
    drafts=$(gh api --paginate "$releases" | jq -r --arg title "$title" '
        .[] | select(.tag_name == "dev" or
            (.draft and .name == $title and ((.tag_name // "") | startswith("untagged-"))))
        | [.id, .draft] | @tsv')
    if [[ -z $drafts ]]; then
        response=$(gh api --method POST "$releases" -f tag_name=dev -F draft=true \
            -f make_latest=false -f target_commitish="$source" -f name="$title" -f body="$notes")
    else
        IFS=$'\t' read -r id draft <<<"$drafts"
        [[ $draft == true && $drafts != *$'\n'* ]]
        response=$(gh api --method PATCH "$releases/$id" \
            -f target_commitish="$source" -f name="$title" -f body="$notes")
    fi
    id=$(jq -er '.id | numbers' <<<"$response")
    for attempt in {1..5}; do
        if gh api "$releases/$id" | jq -e --arg source "$source" --arg notes "$notes" --arg title "$title" \
            '.name == $title and .draft and (.prerelease | not) and
             .target_commitish == $source and .body == $notes' >/dev/null; then
            return
        fi
        if ((attempt < 5)); then
            sleep 2
        fi
    done
    printf 'Dev draft %s does not match commit %s.\n' "$id" "$source" >&2
    return 1
}

finish() {
    local source=${SOURCE_SHA:?} version=${RELEASE_VERSION:?}
    local tag="v$version" image_tag digest tpm_digest ref tpm_ref notes actual base remote_tag
    case $channel in
        dev|stable) image_tag="sha-$source" ;;
        deps) image_tag="$version" ;;
    esac
    digest=$(wait_digest "$image:$image_tag")
    tpm_digest=$(wait_digest "$image:tpm-$image_tag")
    ref="$image@$digest"
    tpm_ref="$image@$tpm_digest"
    verify_image "$ref" "$source" "$version"
    verify_image "$tpm_ref" "$source" "$version"
    sh scripts/smoke-container.sh "$ref" linux/amd64
    sh scripts/smoke-tpm.sh "$tpm_ref" "$ref"
    notes=$(printf 'Container image for linux/amd64: %s\n\nTPM service image for linux/amd64: %s\n\nSource: %s\nVersion: %s' "$ref" "$tpm_ref" "$source" "$version")

    case $channel in
        dev)
            actual=$(branch_head dev)
            [[ $actual == "$source" ]] || return 0
            promote tpm-dev "$tpm_digest"
            promote dev "$digest"
            write_dev_draft "$source" "$notes"
            ;;
        stable)
            promote "tpm-$version" "$tpm_digest"
            promote "$version" "$digest"
            base=$(git rev-parse "$source^")
            actual=$(branch_head main)
            if [[ $actual == "$base" ]]; then
                git push --atomic origin "$source:refs/heads/main" "$source:refs/tags/$tag"
            else
                [[ $actual == "$source" ]]
            fi
            remote_tag=$(git ls-remote --exit-code --tags origin "refs/tags/$tag" | cut -f 1)
            [[ $remote_tag == "$source" ]]
            if ! gh release view "$tag" -R "$repository" >/dev/null 2>&1; then
                gh release create "$tag" --verify-tag --title "$tag" --latest --notes "$notes" -R "$repository"
            fi
            [[ $(gh api "repos/$repository/releases/latest" --jq '.tag_name') == "$tag" ]]
            [[ $(branch_head main) == "$source" ]]
            promote tpm-latest "$tpm_digest"
            promote latest "$digest"
            ;;
        deps)
            remote_tag=$(git ls-remote --exit-code --tags origin "refs/tags/$tag" | cut -f 1)
            [[ $remote_tag == "$source" ]]
            if ! gh release view "$tag" -R "$repository" >/dev/null 2>&1; then
                gh release create "$tag" --verify-tag --title "$tag" --prerelease --latest=false --notes "$notes" -R "$repository"
            fi
            gh release view "$tag" -R "$repository" --json isPrerelease,isDraft \
                --jq '.isPrerelease and (.isDraft | not)' | grep -qx true
            git push origin "$SOURCE_SHA:refs/tags/ci/deps-published/$CUTOFF"
            ;;
    esac
}

stage() {
    if [[ $channel == stable ]]; then
        make_release_commit "$RELEASE_VERSION"
    fi
    [[ $(git rev-parse HEAD) == "$SOURCE_SHA" ]]
}

reserve_weekly() {
    local record
    record=$(weekly_record)
    git fetch origin --tags
    if ! git show-ref --verify --quiet "refs/tags/ci/deps-cutoff/$CUTOFF" ||
        [[ $(git rev-parse "refs/tags/ci/deps-cutoff/$CUTOFF") != "$SOURCE_SHA" ]] ||
        git show-ref --verify --quiet "refs/tags/ci/deps-cutoff/$CUTOFF-uncertain"; then
        echo 'OUBI-CI-004: The scanned source does not match a confirmed weekly checkpoint.' >&2
        return 1
    fi
    if git show-ref --verify --quiet "refs/tags/$record"; then
        [[ $(git rev-parse "$record^{commit}") == "$SOURCE_SHA" ]]
        [[ $(git for-each-ref --format='%(contents:subject)' "refs/tags/$record") == "$RELEASE_VERSION" ]]
    else
        git config user.name 'github-actions[bot]'
        git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
        git tag -a "$record" "$SOURCE_SHA" -m "$RELEASE_VERSION"
    fi
    git push --atomic origin "refs/tags/$record" "$SOURCE_SHA:refs/tags/v$RELEASE_VERSION"
}

push_candidate() {
    local variant=$1 tag=$2 digest=$3 existing status
    if existing=$(lookup_digest "$tag"); then
        [[ $existing == "$digest" ]]
    else
        status=$?
        [[ $status -eq 1 ]] || return "$status"
        skopeo copy --preserve-digests "oci-archive:$ARCHIVES/$variant.tar" "docker://$tag"
    fi
    wait_digest "$tag" "$digest" >/dev/null
}

publish() {
    local variant alias digest
    if [[ $channel == dev && $(branch_head dev) != "$SOURCE_SHA" ]]; then
        return 0
    fi
    if [[ $channel == stable ]]; then
        local current
        current=$(branch_head main)
        [[ $current == "$SOURCE_SHA" || $current == "$(git rev-parse HEAD^)" ]]
    fi
    [[ $(cat "$REPORTS/source") == "$SOURCE_SHA" ]]
    (cd "$ARCHIVES" && sha256sum --strict -c "$REPORTS/archives.sha256")
    alias="sha-$SOURCE_SHA"
    if [[ $channel == deps ]]; then
        reserve_weekly
        alias=$RELEASE_VERSION
    fi
    for variant in oubi tpm; do
        digest=$(python3 scripts/image-manifest.py "$ARCHIVES/$variant.tar" "$SOURCE_SHA" "$RELEASE_VERSION")
        [[ $(cat "$REPORTS/$variant.digest") == "$digest" ]]
        local prefix=""
        if [[ $variant == tpm ]]; then
            prefix="tpm-"
        fi
        push_candidate "$variant" "$image:$prefix$alias" "$digest"
    done
    finish
}

case ${1:?} in
    prepare) prepare ;;
    stage) stage ;;
    publish) publish ;;
    *) exit 2 ;;
esac

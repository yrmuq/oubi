#!/usr/bin/env bash
set -euo pipefail

repository=${GITHUB_REPOSITORY:?}
channel=${CHANNEL:?}
image=${IMAGE:?}

branch_head() {
    git ls-remote --exit-code origin "refs/heads/$1" | cut -f 1
}

bot_identity() {
    git config user.name 'github-actions[bot]'
    git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
}

make_version_commit() {
    local version=$1 release_date
    release_date=$(git show -s --format=%cI HEAD)
    bot_identity
    printf '%s\n' "$version" > VERSION
    git add VERSION
    GIT_AUTHOR_DATE=$release_date GIT_COMMITTER_DATE=$release_date \
        git commit -m "Add version $version" >&2
}

weekly_record() {
    [[ $CUTOFF =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]
    printf 'ci/weekly-release/%s' "$CUTOFF"
}

candidate_tag() {
    if [[ $channel == dev ]]; then
        printf '%s:%sdev-sha-%s' "$image" "$1" "$2"
    else
        printf '%s:%ssha-%s-%s' "$image" "$1" "$2" "$3"
    fi
}

prepare() {
    local base version source architecture='["amd64"]' latest record tags platform variant prefix ref digest restored='{}'
    local -a allocated=()
    base=$(git rev-parse HEAD)
    version=$(cat VERSION)
    if [[ $channel != dev && -f dependencies/cpu-arm64.lock.txt ]]; then
        architecture='["amd64","arm64"]'
    fi
    case $channel in
        dev)
            [[ $(branch_head dev) == "$base" ]] || return 0
            ;;
        feature)
            [[ $GITHUB_REF == refs/heads/main ]]
            version=$(sh scripts/bump-version.sh feature VERSION)
            make_version_commit "$version"
            ref=$(branch_head main)
            [[ $ref == "$base" || $ref == "$(git rev-parse HEAD)" ]]
            ;;
        weekly)
            record=$(weekly_record)
            git fetch origin --tags
            if git show-ref --verify --quiet "refs/tags/ci/weekly-published/$CUTOFF"; then
                return 0
            fi
            latest=$(gh api "repos/$repository/releases/latest" --jq '.tag_name')
            if git show-ref --verify --quiet "refs/tags/$record"; then
                [[ $(git rev-parse "$record^{commit}") == "$base" ]]
                version=$(git for-each-ref --format='%(contents:subject)' "refs/tags/$record")
                if [[ $latest != "v$version" ]]; then
                    git merge-base --is-ancestor "$latest^" "$base" || return 0
                fi
            else
                git merge-base --is-ancestor "$latest^" "$base" || return 0
                [[ $(sh scripts/program-changes.sh "$latest" "$base") == true ]] || return 0
                tags=$(gh api --paginate "/users/${repository%/*}/packages/container/${repository#*/}/versions" --jq '.[].metadata.container.tags[]')
                mapfile -t allocated <<<"$tags"$'\n'"$(git for-each-ref --format='%(contents:subject)' 'refs/tags/ci/weekly-release')"
                version=$(sh scripts/bump-version.sh weekly VERSION "${allocated[@]}")
            fi
            make_version_commit "$version"
            SOURCE_SHA=$(git rev-parse HEAD) RELEASE_VERSION=$version reserve_weekly
            ;;
        *) echo "OUBI-CI-005: Unknown publication channel $channel" >&2; return 1 ;;
    esac
    source=$(git rev-parse HEAD)
    [[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
    for platform in $(jq -r '.[]' <<<"$architecture"); do
        for variant in oubi tpm; do
            prefix=''
            if [[ $variant == tpm ]]; then prefix=tpm-; fi
            ref=$(candidate_tag "$prefix" "$source" "$platform")
            if digest=$(existing_digest "$ref"); then
                restored=$(jq -c --arg key "$variant-$platform" --arg ref "$image@$digest" '.[$key] = $ref' <<<"$restored")
            elif [[ $? != 1 ]]; then
                return 1
            fi
        done
    done
    {
        printf 'version=%s\nsource=%s\narchitectures=%s\n' "$version" "$source" "$architecture"
        printf 'restored=%s\n' "$restored"
        printf 'labels<<EOF\n'
        printf 'org.opencontainers.image.source=https://github.com/%s\n' "$repository"
        printf 'org.opencontainers.image.revision=%s\n' "$source"
        printf 'org.opencontainers.image.version=%s\n' "$version"
        printf 'org.opencontainers.image.licenses=GPL-3.0-only\nEOF\n'
    } >> "$GITHUB_OUTPUT"
}

stage() {
    if [[ $channel != dev ]]; then
        make_version_commit "$RELEASE_VERSION"
    fi
    [[ $(git rev-parse HEAD) == "$SOURCE_SHA" ]]
}

read_digest() {
    skopeo inspect --raw --no-creds "docker://$1" | sha256sum | awk '{print "sha256:" $1}'
}

wait_public() {
    local target=$1 expected=$2 attempt actual
    for attempt in {1..6}; do
        if actual=$(read_digest "$target") && [[ $actual == "$expected" ]]; then
            return 0
        fi
        if ((attempt < 6)); then sleep 10; fi
    done
    printf 'OUBI-CI-006: Public manifest %s did not resolve to %s\n' "$target" "$expected" >&2
    return 1
}

immutable_image() {
    local archive=$1 target=$2 expected=$3
    if ! check_immutable_alias "$target" "$expected"; then
        return 1
    fi
    if [[ -z $EXISTING_DIGEST ]]; then
        skopeo copy --preserve-digests "oci-archive:$archive" "docker://$target"
    fi
    wait_public "$target" "$expected"
}

existing_digest() {
    local result digest
    if result=$(docker buildx imagetools inspect "$1" 2>&1); then
        digest=$(awk '$1 == "Digest:" {print $2; exit}' <<<"$result")
        if [[ $digest =~ ^sha256:[a-f0-9]{64}$ ]]; then
            printf '%s\n' "$digest"
            return 0
        fi
    elif grep -Eiq 'manifest unknown|name unknown|not found' <<<"$result"; then
        return 1
    fi
    printf '%s\n' "$result" >&2
    return 2
}

check_immutable_alias() {
    if EXISTING_DIGEST=$(existing_digest "$1"); then
        if [[ $EXISTING_DIGEST != "$2" ]]; then
            printf 'OUBI-CI-007: Image tag %s already points to a different digest\n' "$1" >&2
            return 1
        fi
    elif [[ $? != 1 ]]; then
        return 1
    fi
}

promote() {
    local target=$1 digest=$2
    docker buildx imagetools create --prefer-index=false -t "$target" "$image@$digest"
    wait_public "$target" "$digest"
}

write_dev_draft() {
    local notes=$1 endpoint="repos/$repository/releases" id
    id=$(gh api --paginate "$endpoint" --jq '.[] | select(.draft and .name == "Development build") | .id')
    if [[ -z $id ]]; then
        id=$(gh api --method POST "$endpoint" -f tag_name=dev -F draft=true -f make_latest=false \
            -f target_commitish="$SOURCE_SHA" -f name='Development build' -f body="$notes" --jq .id)
    else
        [[ $id =~ ^[0-9]+$ ]]
        gh api --method PATCH "$endpoint/$id" -f target_commitish="$SOURCE_SHA" -f body="$notes" >/dev/null
    fi
    mapfile -t assets < <(gh api "$endpoint/$id/assets" --paginate --jq '.[].id')
    for asset in "${assets[@]}"; do
        gh api --method DELETE "$endpoint/assets/$asset"
    done
    gh api "$endpoint/$id" | jq -e --arg sha "$SOURCE_SHA" --arg notes "$notes" \
        '.draft and (.prerelease | not) and .target_commitish == $sha and .body == $notes and (.assets | length == 0)' >/dev/null
}

reserve_weekly() {
    local record base
    record=$(weekly_record)
    base=$(git rev-parse HEAD^)
    git fetch origin --tags
    if git show-ref --verify --quiet "refs/tags/$record"; then
        [[ $(git rev-parse "$record^{commit}") == "$base" ]]
        [[ $(git for-each-ref --format='%(contents:subject)' "refs/tags/$record") == "$RELEASE_VERSION" ]]
    else
        git tag -a "$record" "$base" -m "$RELEASE_VERSION"
        git push origin "refs/tags/$record"
    fi
}

publish_version() {
    local tag="v$RELEASE_VERSION" base current current_version
    base=$(git rev-parse "$SOURCE_SHA^")
    current=$(branch_head main)
    if [[ $current == "$base" ]]; then
        git push --atomic origin "$SOURCE_SHA:refs/heads/main" "$SOURCE_SHA:refs/tags/$tag"
    else
        [[ $channel == weekly || $current == "$SOURCE_SHA" ]]
        git push origin "$SOURCE_SHA:refs/tags/$tag"
        if [[ $current != "$SOURCE_SHA" ]]; then
            git fetch origin main
            git switch --detach FETCH_HEAD
            current_version=$(cat VERSION)
            if [[ ${current_version%.*} == "${RELEASE_VERSION%.*}" ]] && \
                (( ${current_version##*.} < ${RELEASE_VERSION##*.} )); then
                make_version_commit "$RELEASE_VERSION"
                git push origin HEAD:refs/heads/main
            fi
        fi
    fi
    [[ $(git ls-remote origin "refs/tags/$tag" | cut -f 1) == "$SOURCE_SHA" ]]
}

publish() {
    local architecture variant prefix digest target raw notes version_tag public_config
    local -a architectures references
    local oubi_digest tpm_digest
    mapfile -t architectures < <(jq -er '.[]' <<<"$ARCHITECTURES")
    [[ ${#architectures[@]} -gt 0 ]]
    if [[ $channel == dev ]]; then
        [[ $(branch_head dev) == "$SOURCE_SHA" ]] || return 0
    elif [[ $channel == feature ]]; then
        [[ $(branch_head main) == "$(git rev-parse HEAD^)" || $(branch_head main) == "$SOURCE_SHA" ]]
    else
        reserve_weekly
    fi
    if [[ $channel != dev ]]; then
        public_config=$(mktemp -d)
    fi
    notes="Source: $SOURCE_SHA"$'\n'"Version: $RELEASE_VERSION"$'\n'"Platforms: ${architectures[*]}"
    for variant in oubi tpm; do
        prefix=''
        if [[ $variant == tpm ]]; then prefix=tpm-; fi
        references=()
        for architecture in "${architectures[@]}"; do
            archive="$ARCHIVES/candidates-$SOURCE_SHA-$architecture/$variant.tar"
            digest=$(python3 scripts/image-manifest.py "$archive" "$SOURCE_SHA" "$RELEASE_VERSION" "$architecture")
            target=$(candidate_tag "$prefix" "$SOURCE_SHA" "$architecture")
            if [[ $channel != dev ]]; then
                [[ $(cat "$REPORTS/scanned-$SOURCE_SHA-$architecture/source") == "$SOURCE_SHA" ]]
                [[ $(cat "$REPORTS/scanned-$SOURCE_SHA-$architecture/platform") == "linux/$architecture" ]]
                (cd "$ARCHIVES/candidates-$SOURCE_SHA-$architecture" && sha256sum --strict -c "$REPORTS/scanned-$SOURCE_SHA-$architecture/archives.sha256")
                [[ $(cat "$REPORTS/scanned-$SOURCE_SHA-$architecture/$variant.digest") == "$digest" ]]
            fi
            immutable_image "$archive" "$target" "$digest"
            references+=("$image@$digest")
        done
        if [[ $channel != dev ]]; then
            target="$image:${prefix}sha-$SOURCE_SHA"
            docker buildx imagetools create -t "$target" "${references[@]}"
            digest=$(existing_digest "$target")
            wait_public "$target" "$digest"
            raw=$(skopeo inspect --raw --no-creds "docker://$image@$digest")
            jq -e --argjson platforms "$ARCHITECTURES" '
                ([.manifests[].platform.architecture] | sort) == ($platforms | sort) and
                all(.manifests[]; .platform.os == "linux")' <<<"$raw" >/dev/null
            for item in "${references[@]}"; do
                jq -e --arg digest "${item#*@}" 'any(.manifests[]; .digest == $digest)' <<<"$raw" >/dev/null
            done
            for architecture in "${architectures[@]}"; do
                docker --config "$public_config" pull --platform "linux/$architecture" "$image@$digest"
            done
            check_immutable_alias "$image:$prefix$RELEASE_VERSION" "$digest"
            promote "$image:$prefix$RELEASE_VERSION" "$digest"
        fi
        if [[ $variant == oubi ]]; then oubi_digest=$digest; else tpm_digest=$digest; fi
        notes+=$'\n\n'"$variant image: $image@$digest"
    done
    if [[ $channel == dev ]]; then
        [[ $(branch_head dev) == "$SOURCE_SHA" ]] || return 0
        promote "$image:tpm-dev" "$tpm_digest"
        promote "$image:dev" "$oubi_digest"
        write_dev_draft "$notes"
        return
    fi
    publish_version
    version_tag="v$RELEASE_VERSION"
    if ! gh release view "$version_tag" --repo "$repository" >/dev/null 2>&1; then
        gh release create "$version_tag" --repo "$repository" --verify-tag --title "$version_tag" --latest --notes "$notes"
    fi
    gh api "repos/$repository/releases/latest" | jq -e --arg tag "$version_tag" \
        '.tag_name == $tag and (.draft | not) and (.prerelease | not)' >/dev/null
    promote "$image:tpm-latest" "$tpm_digest"
    promote "$image:latest" "$oubi_digest"
    if [[ $channel == weekly ]]; then
        git push origin "$SOURCE_SHA:refs/tags/ci/weekly-published/$CUTOFF"
    fi
}

case ${1:?} in
    prepare) prepare ;;
    stage) stage ;;
    publish) publish ;;
    *) exit 2 ;;
esac

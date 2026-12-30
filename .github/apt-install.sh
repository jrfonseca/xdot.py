#!/bin/sh
#
# Install packages on a GitHub runner, whose package mirror sometimes stalls.
#
# Usage: .github/apt-install.sh PACKAGES...
#
# Only the downloads have a time limit, since interrupting dpkg could leave
# packages half installed.  Every attempt opens new connections, and keeps the
# packages that the previous ones downloaded.
#

set -eu

attempts=5
limit=${APT_TIMEOUT:-120}  # seconds; downloads usually take less than 30

download() {
    sudo timeout -k 10 "$limit" apt-get update -q &&
        sudo timeout -k 10 "$limit" apt-get install -q -y --no-install-recommends --download-only "$@"
}

attempt=1
until download "$@"
do
    if [ "$attempt" -ge "$attempts" ]
    then
        echo "::error::package download failed $attempts times"
        exit 1
    fi
    echo "::warning::package download failed or took over $limit s (attempt $attempt of $attempts)"
    attempt=$((attempt + 1))
    sleep 5
done

sudo apt-get install -qq -y --no-install-recommends "$@"

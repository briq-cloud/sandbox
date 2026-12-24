#!/usr/bin/env bash
# usage: tests/iptables-check.sh <image>
# The image is the pinned base of Dockerfile.iptables with iptables added and nothing else, and the
# rules a container engine needs apply in it.
set -euo pipefail
image=${1:?usage: iptables-check.sh <image>}
base=$(sed -n 's/^FROM //p' "$(dirname "$0")/../Dockerfile.iptables")
[[ $base == *@sha256:* ]]

packages() { docker run --rm "$1" dpkg-query -W -f='${Package} ${Version}\n' | LC_ALL=C sort; }
before=$(packages "$base")
after=$(packages "$image")
[[ -n $before && -n $after ]]
changed=$(LC_ALL=C comm -23 <(echo "$before") <(echo "$after"))
[[ -z $changed ]] || { echo "changed or removed packages: $changed" >&2; exit 1; }
added=$(LC_ALL=C comm -13 <(echo "$before") <(echo "$after") | cut -d' ' -f1 | tr '\n' ' ')
want='iptables libip4tc2 libip6tc2 libnetfilter-conntrack3 libnfnetlink0 libnftnl11 '
[[ $added == "$want" ]] || { echo "added packages: $added, want: $want" >&2; exit 1; }

node_before=$(docker run --rm "$base" sha256sum /usr/local/bin/node)
node_after=$(docker run --rm "$image" sha256sum /usr/local/bin/node)
[[ $node_before == "$node_after" ]]

# One layer on top of the base's.
layers() { docker image inspect "$1" --format '{{json .RootFS.Layers}}'; }
old=$(layers "$base")
new=$(layers "$image")
jq -en --argjson old "$old" --argjson new "$new" \
  '($new | length) == ($old | length) + 1 and $new[:($old | length)] == $old' > /dev/null

docker run --rm --cap-add NET_ADMIN "$image" sh -ec '
  iptables --version
  iptables -t nat -A POSTROUTING -s 10.9.0.0/24 -j MASQUERADE
  iptables -t nat -A PREROUTING -p tcp --dport 8081 -j REDIRECT --to-ports 8080
  iptables -t nat -A PREROUTING -p tcp --dport 8082 -j DNAT --to-destination 10.9.0.2:80
  iptables -A FORWARD -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT'

echo "Added: $added"
size() { docker image inspect "$1" --format '{{.Size}}'; }
echo "Uncompressed bytes: $(size "$base") before, $(size "$image") after."

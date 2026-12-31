#!/usr/bin/env bash
# Boots the t3os image as a briq would (a volume at /home, the first boot's downloads) and checks
# what it promises. Needs Docker with --privileged: the image runs Docker and makes cgroups.
#   tests/t3os-smoke.sh IMAGE
set -euo pipefail
image=$1
here=$(cd "$(dirname "$0")" && pwd)
name=t3os-smoke-$$
fail() { echo "FAIL: $*" >&2; docker logs "$name" 2>&1 | tail -30 >&2; exit 1; }
cleanup() {
  docker rm -f -v "$name" >/dev/null 2>&1 || true
  docker volume rm "$name" >/dev/null 2>&1 || true
  docker network rm "$name" >/dev/null 2>&1 || true
}
trap cleanup EXIT

# Neither may be redistributed, and no password may be shared between briqs.
docker run --rm "$image" bash -c '! test -e /opt/google/chrome/chrome && ! command -v claude && ! test -e /home/agent/.t3 &&
  ! find /home /root /etc /opt -name vncpasswd -type f | grep .' ||
  { echo "FAIL: the image carries Chrome, Claude Code, a screen password or T3 Code state" >&2; exit 1; }

docker network create "$name" >/dev/null
# volume-nocopy: as on a briq, the volume starts empty.
docker run -d --privileged --cgroupns=private --name "$name" --network "$name" \
  --mount "type=volume,src=$name,dst=/home,volume-nocopy=true" "$image" >/dev/null
ip=$(docker inspect -f "{{(index .NetworkSettings.Networks \"$name\").IPAddress}}" "$name")
base=http://$ip:8080

wait_ready() {
  for _ in $(seq 180); do
    curl -fs -m 5 "$base/_t3os/ready" >/dev/null && return
    sleep 2
  done
  docker exec "$name" bash -c 'tail -n 20 /var/log/t3os-briq/*.log | grep -vi token' >&2 || true
  fail "not ready: $(curl -s -m 5 "$base/_t3os/ready")"
}
status() { curl -s -o /dev/null -m 15 -w '%{http_code}' "$@"; }
expect() { # WHAT WANTED CURL_ARGS...
  local what=$1 wanted=$2 got
  shift 2
  got=$(status "$@")
  [[ $got == "$wanted" ]] || fail "$what: $got, not $wanted"
  echo "ok: $what ($got)"
}

start=$(date +%s)
wait_ready
echo "ok: ready $(($(date +%s) - start)) s after the start, with Chrome and Claude Code"
for tool in "google-chrome-stable --version" "claude --version" "codex --version" "t3 --version" "docker version -f {{.Server.Version}}" "gh --version" "node --version"; do
  docker exec -u agent -e HOME=/home/agent "$name" bash -lc "$tool" | sed -n 1p || fail "$tool"
done
# Chrome runs from its unpacked files at once; apt learns about it after.
for _ in $(seq 60); do docker exec "$name" test -e /var/cache/t3os-briq/google-chrome.deb || break; sleep 2; done
docker exec "$name" dpkg -s google-chrome-stable 2>/dev/null | grep -qx 'Status: install ok installed' || fail "apt does not know Chrome"
[[ $(docker exec "$name" stat -c %a / /etc /opt /usr /usr/bin /usr/share | sort -u) == 755 ]] || fail "unpacking Chrome changed a directory's mode"
echo "ok: apt knows Chrome"
for _ in $(seq 30); do docker exec "$name" test -e /home/agent/.config/t3os/first-project || break; sleep 1; done
! docker exec "$name" test -e /home/agent/.config/t3os/first-project || fail "T3 Code has no first project"
echo "ok: T3 Code has its first project"
docker exec "$name" docker run --rm hello-world >/dev/null || fail "Docker inside"
echo "ok: Docker runs a container"

expect "screens page" 200 "$base/screens"
expect "root opens the screens" 302 "$base/"
expect "view page" 200 "http://$ip:8081/"
expect "no T3 Code on the view port" 404 -X POST "http://$ip:8081/_t3os/t3"
expect "no pairing for another origin" 403 -X POST -H "Origin: https://other.example" "$base/_t3os/t3"
expect "no screen for another origin" 403 -H "Origin: https://other.example" "$base/_t3os/vnc/main"
expect "no change to T3 Code from another origin" 403 -X POST -H "Origin: https://other.example" "$base/api/auth/pairing-token"
status -H "X-Forwarded-Host: watch.example" "http://$ip:8081/" >/dev/null
! docker exec "$name" grep -q watch.example /run/t3os-briq/origin || fail "the watch-only address is used for pairing"
docker exec "$name" pkill -x openbox
for _ in $(seq 20); do docker exec "$name" pgrep -x openbox >/dev/null && break; sleep 1; done
docker exec "$name" pgrep -x openbox >/dev/null || fail "a stopped service did not start again"
echo "ok: a stopped service starts again"
got=$(docker run --rm --network "$name" curlimages/curl:8.17.0 -s -o /dev/null -w '%{http_code}' "$base/screens")
[[ $got == 403 ]] || fail "another container got $got"
echo "ok: another container is refused ($got)"
expect "T3 Code makes no pairing link for a visitor" 401 -X POST -H "Content-Type: application/json" -d '{}' "$base/api/auth/pairing-token"
location=$(curl -s -m 30 -D - -o /dev/null -X POST -H "Origin: http://$ip:8080" "$base/_t3os/t3" | tr -d '\r' | sed -n 's/^location: //Ip')
[[ $location == /pair#token=?* ]] || fail "the T3 Code button gave no pairing link"
jar=$(mktemp)
curl -fs -m 30 -c "$jar" -o /dev/null -H "Content-Type: application/json" -d "{\"credential\":\"${location#*token=}\"}" \
  "$base/api/auth/browser-session" || fail "the pairing link does not pair"
cookie=$(awk '$6 ~ /^t3_session/ { print $6 "=" $7 }' "$jar")
rm "$jar"
paired() { [[ $(curl -s -m 15 -b "$cookie" "$base/api/auth/session" | jq .authenticated) == true ]]; }
paired || fail "not paired after the button"
echo "ok: one button pairs the browser"

# Two agent sessions at once, as the desktop tools of Claude Code drive them.
# Written by the agent user itself: `docker cp` would keep the checkout's owner and mode.
docker exec -i -u agent "$name" sh -c 'cat >/tmp/agent.py' <"$here/t3os/agent.py"
for session in one two; do
  docker exec -d -u agent -e HOME=/home/agent "$name" bash -c "python3 /tmp/agent.py session-$session 'data:text/html,<title>$session</title>' >/tmp/$session.out 2>&1"
done
for _ in $(seq 60); do
  docker exec "$name" bash -c 'grep -q "windows ->" /tmp/one.out && grep -q "windows ->" /tmp/two.out' 2>/dev/null && break
  sleep 2
done
docker exec "$name" bash -c 'grep -h "windows ->" /tmp/one.out /tmp/two.out' ||
  { docker exec "$name" bash -c 'tail -n 20 /tmp/one.out /tmp/two.out' >&2; fail "the agent sessions showed no windows"; }
docker exec "$name" bash -c 'grep -q "windows ->.* one - Google Chrome" /tmp/one.out && ! grep -q "two - Google Chrome" /tmp/one.out' || fail "the first session's screen"
docker exec "$name" bash -c 'grep -q "windows ->.* two - Google Chrome" /tmp/two.out' || fail "the second session's screen"
[[ $(curl -s "$base/_t3os/api/state" | jq '.screens | length') == 3 ]] || fail "three screens expected"
echo "ok: two sessions, each with its own screen and Chrome"
docker cp "$here/t3os/vnc_input.py" "$name:/tmp/vnc_input.py"
docker exec "$name" python3 /tmp/vnc_input.py | tee /tmp/$name.input
grep -q "control 8080 .*'x:333', 'y:222'" /tmp/$name.input || fail "take over does not reach the screen"
grep -q "view-only 8081 .*'x:10', 'y:10'" /tmp/$name.input || fail "the view-only link reaches the screen"
echo "ok: take over moves the pointer, view only does not"

# The main screen has a browser open too.
docker exec -d -u agent -e HOME=/home/agent -e DISPLAY=:99 "$name" google-chrome --password-store=basic \
  --no-first-run --no-default-browser-check 'data:text/html,<title>main</title>'
main_browser() {
  for _ in $(seq 30); do
    docker exec -u agent -e DISPLAY=:99 "$name" xdotool search --onlyvisible --name "main - Google Chrome" >/dev/null 2>&1 && return
    sleep 1
  done
  fail "$1"
}
main_browser "no browser on the main screen"
sleep 30 # Chrome notes its tabs on disk

# A cold start of a briq: the processes die where they are and /tmp comes back empty. Everything
# comes back by itself, with the same passwords and pairing store.
before=$(docker exec "$name" sha256sum /home/agent/.config/t3os/vncpasswd)
docker exec "$name" rm -rf /tmp/t3os-spaces
docker kill "$name" >/dev/null
docker start "$name" >/dev/null
ip=$(docker inspect -f "{{(index .NetworkSettings.Networks \"$name\").IPAddress}}" "$name")
base=http://$ip:8080
wait_ready
[[ $before == "$(docker exec "$name" sha256sum /home/agent/.config/t3os/vncpasswd)" ]] || fail "screen passwords changed over a restart"
paired || fail "the browser has to pair again after a restart"
docker exec "$name" bash -c 'docker image inspect hello-world >/dev/null' || fail "Docker images after a restart"
main_browser "the main screen's browser did not come back"
docker exec "$name" rm -f /tmp/one.out
docker exec -d -u agent -e HOME=/home/agent "$name" bash -c "python3 /tmp/agent.py session-one '' >/tmp/one.out 2>&1"
for _ in $(seq 60); do
  docker exec "$name" grep -q "windows ->" /tmp/one.out 2>/dev/null && break
  sleep 2
done
docker exec "$name" grep -q "windows ->.* one - Google Chrome" /tmp/one.out ||
  { docker exec "$name" tail -n 20 /tmp/one.out >&2; fail "the session's browser did not come back"; }
echo "ok: back after a cold start, with the browsers"

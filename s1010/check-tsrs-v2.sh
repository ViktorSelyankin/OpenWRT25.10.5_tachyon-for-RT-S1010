#!/usr/bin/env bash
set -euo pipefail

core=$(realpath "${1:?Core executable required}")
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
cd "$scratch"

# Real TSRS v2 fixtures from a pinned tachyon-lists snapshot.
lists=https://raw.githubusercontent.com/Dushnilin/tachyon-lists/554ece14d2086af392aa7fce20db560d916ef5d5/release/tachyon
curl -fsSL --retry 3 "$lists/youtube.trs" -o youtube.trs
curl -fsSL --retry 3 "$lists/discord.trs" -o discord.trs
sha256sum -c <<'HASHES'
0559117e3c2a7fcea384d342b9642e0ba068e72d4cfc48c888311ee3a56776f1  youtube.trs
bde76561dfdd359f3346aab7e08d530875f9708b7cfd0dd01435ba232f70e418  discord.trs
HASHES

cat > config.json <<'CONFIG'
{
  "log": {"level": "info"},
  "outbounds": [{"type": "direct", "tag": "direct"}],
  "route": {
    "rule_set": [
      {"type": "local", "tag": "youtube-test", "format": "binary", "path": "youtube.trs"},
      {"type": "local", "tag": "discord-test", "format": "trs", "path": "discord.trs"}
    ],
    "rules": [{"rule_set": ["youtube-test", "discord-test"], "action": "reject"}],
    "final": "direct"
  }
}
CONFIG

# No listeners or outbound traffic are needed to exercise runtime loading.
status=0
timeout -k 2 6 qemu-mipsel -cpu 24Kc "$core" run -c config.json --disable-color > runtime.log 2>&1 || status=$?
cat runtime.log
test "$status" -eq 124
grep -Fq 'loaded rule-set youtube-test via mmap' runtime.log
grep -Fq 'loaded rule-set discord-test via mmap' runtime.log

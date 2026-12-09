#!/usr/bin/env bash
# One codex-exec run against the canned Responses API: `logika-demo/run.sh SCENARIO`
# (basic, retry, forbidden, fuzzy, compaction). Under `logika test "logika-demo/run.sh basic"`
# its spans are captured and judged against logika.json.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(dirname "$here")"
scenario="${1:?scenario}"
exe="${CODEX_EXEC:-$root/codex-rs/target/debug/codex-exec}"

work="$(mktemp -d "${TMPDIR:-/tmp}/codex-logika-$scenario.XXXX")"
home="$work/home"
repo="$work/repo"
mkdir -p "$home/rules" "$repo/build"
port="$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"

cat > "$home/config.toml" <<TOML
model = "gpt-5.5"
model_provider = "fake"
model_auto_compact_token_limit = 20000

[features]
apply_patch_freeform = true

[model_providers.fake]
name = "fake"
base_url = "http://127.0.0.1:$port/v1"
wire_api = "responses"
env_key = "FAKE_OPENAI_KEY"
stream_max_retries = 3
request_max_retries = 0
TOML
# The user's exec policy: removing things is never allowed.
echo 'prefix_rule(pattern = ["rm"], decision = "forbidden")' > "$home/rules/default.rules"

cat > "$repo/shop.py" <<'PY'
TAX = 0.17


def total(items):
    amount = 0
    for item in items:
        if item.taxable:
            amount += item.price * TAX
    return amount
PY
git -C "$repo" init -q && git -C "$repo" add -A && git -C "$repo" -c user.email=demo@example.org -c user.name=demo commit -qm init

python3 "$here/fake_responses.py" "$port" "$scenario" > "$work/fake.log" 2>&1 &
fake=$!
trap 'kill $fake 2>/dev/null || true' EXIT
until grep -q "fake responses" "$work/fake.log" 2>/dev/null; do sleep 0.1; done

status=0
CODEX_HOME="$home" FAKE_OPENAI_KEY=fake LOGIKA_LEDGER="$root/logika.json" \
  "$exe" --skip-git-repo-check -s workspace-write -C "$repo" \
  "Do the $scenario task." < /dev/null || status=$?
echo "--- $scenario: exit $status; shop.py after the run:"
cat "$repo/shop.py"
exit $status

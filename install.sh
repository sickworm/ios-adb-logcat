#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ "$(uname -s)" != Darwin ]]; then echo 'Requires macOS.' >&2; exit 1; fi
# Reuse existing tools; Homebrew is only needed when a dependency is missing.
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/Library/Android/sdk/platform-tools"
if [[ -n "${ANDROID_HOME:-}" ]]; then export PATH="$PATH:$ANDROID_HOME/platform-tools"; fi
if [[ -n "${ANDROID_SDK_ROOT:-}" ]]; then export PATH="$PATH:$ANDROID_SDK_ROOT/platform-tools"; fi
needs=()
python_bin=""
for candidate in python3.14 python3.13 python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3,11))'; then python_bin="$(command -v "$candidate")"; break; fi
done
[[ -n "$python_bin" ]] || needs+=(python)
for tool in idevice_id ideviceinfo idevicesyslog; do
  if ! command -v "$tool" >/dev/null; then needs+=(libimobiledevice); break; fi
done
if [[ ${#needs[@]} -gt 0 ]]; then
  command -v brew >/dev/null || { echo 'Install Homebrew from https://brew.sh, then rerun this script.' >&2; exit 1; }
  brew install "${needs[@]}"
fi
if ! command -v adb >/dev/null; then
  command -v brew >/dev/null || { echo 'Install Android SDK platform-tools or Homebrew, then rerun.' >&2; exit 1; }
  brew install --cask android-platform-tools
fi
if [[ -z "$python_bin" ]]; then python_bin="$(brew --prefix python)/bin/python3"; fi
xcrun --find devicectl >/dev/null 2>&1 || { echo 'Install full Xcode, open it once, then select its developer directory with xcode-select.' >&2; exit 1; }
install_root="$HOME/.local/share/ios-adb-logcat"
mkdir -p "$install_root" "$HOME/.local/bin"
"$python_bin" -m venv "$install_root/venv"
"$install_root/venv/bin/python" -m pip install --disable-pip-version-check --upgrade "$(pwd)"
ln -sfn "$install_root/venv/bin/ios-adb-logcat" "$HOME/.local/bin/ios-adb-logcat"
# Persist in both login and interactive zsh; a marked line makes reruns idempotent.
path_line='export PATH="$HOME/.local/bin:$PATH" # ios-adb-logcat'
for profile in "$HOME/.zprofile" "$HOME/.zshrc"; do
  if ! /usr/bin/grep -Fq '# ios-adb-logcat' "$profile" 2>/dev/null; then printf '\n%s\n' "$path_line" >> "$profile"; fi
done
export PATH="$HOME/.local/bin:$PATH"
ios-adb-logcat doctor
printf '\nInstalled. Run: ios-adb-logcat start\nCurrent terminal: export PATH="$HOME/.local/bin:$PATH"\n'

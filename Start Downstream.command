#!/bin/zsh
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
cd "$(dirname "$0")" || exit 1
python3 launch.py
status_code=$?
if [ "$status_code" -ne 0 ]; then
  echo "Downstream stopped with an error. See the setup guide in README.md."
  read -r "reply?Press Return to close this window."
fi
exit "$status_code"


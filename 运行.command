#!/bin/zsh
set -eu
cd "$(dirname "$0")"
if [[ ! -x runtime/bin/python ]]; then
  python3 install.py --analysis
fi
library_url=$(python3 kb.py start)
/usr/bin/open "$library_url"

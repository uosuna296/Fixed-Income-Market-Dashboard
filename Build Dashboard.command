#!/bin/zsh
# Double-click to run. Uses this project's own Python environment (.venv), no activation needed.
cd "${0:A:h}" || exit 1
if [ ! -x .venv/bin/python ]; then
  echo "First run: setting up the Python environment (one time, about a minute)..."
  /usr/bin/python3 -m venv .venv && .venv/bin/python -m pip install -q --upgrade pip && .venv/bin/python -m pip install -q -r app/requirements.txt || { echo "Setup failed."; read -k1 "?Press any key to close."; exit 1; }
fi
echo "== HTML Market Dashboard =="
.venv/bin/python app/update_data.py || { echo; echo "Something went wrong (see above)."; read -k1 "?Press any key to close."; exit 1; }
.venv/bin/python app/build_dashboard.py || { echo; echo "Something went wrong (see above)."; read -k1 "?Press any key to close."; exit 1; }
echo; read -k1 "?Done. Press any key to close."

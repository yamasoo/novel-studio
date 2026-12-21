#!/bin/sh
cd "$(dirname "$0")"
# 預設用專案裡的 .venv；想放在別處就設 NS_VENV（例如沙箱會限制工作區寫入的環境）
VENV="${NS_VENV:-$PWD/.venv}"
if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv "$VENV" || exit 1
fi
# requirements.txt 有變動（例如更新了工作台）就重新安裝套件
if ! cmp -s requirements.txt "$VENV/requirements.installed"; then
  "$VENV/bin/pip" install -r requirements.txt || exit 1
  cp requirements.txt "$VENV/requirements.installed"
fi

while true; do
  "$VENV/bin/python" app.py
  CODE=$?
  if [ "$CODE" -eq 42 ]; then
    echo "[update] 正在執行更新..."
    if ! "$VENV/bin/python" tools/updater.py; then
      echo "[update] 更新失敗，請檢視 .studio/update.log"
      exit 1
    fi
    echo "[update] 更新完成，重新啟動小說工作台..."
    continue
  elif [ "$CODE" -eq 75 ]; then
    continue
  fi
  exit "$CODE"
done

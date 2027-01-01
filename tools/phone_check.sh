#!/usr/bin/env bash
# Uses the RELEASE app on an emulator like a person would: no server, real prices, screen off.
set -uo pipefail
APK=$1; P=com.haitham.bot; OUT=phone; mkdir -p $OUT
dump() { for _ in 1 2 3 4; do adb shell uiautomator dump /sdcard/u.xml >/dev/null 2>&1 && adb pull /sdcard/u.xml $OUT/u.xml >/dev/null 2>&1 && return 0; sleep 2; done; return 1; }
texts() { dump; python3 - <<'PY'
import re,html
print(" | ".join(html.unescape(t) for t in re.findall(r' text="([^"]+)"', open("phone/u.xml", encoding="utf8").read())))
PY
}
tap() { dump; python3 - "$1" > $OUT/xy <<'PY'
import re,html,sys
for n in re.findall(r"<node[^>]+>", open("phone/u.xml", encoding="utf8").read()):
    t = html.unescape(re.search(r' text="([^"]*)"', n).group(1))
    if t.startswith(sys.argv[1]):
        a,b,c,d = map(int, re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', n).groups()); print((a+c)//2, (b+d)//2); break
PY
  [ -s $OUT/xy ] && adb shell input tap $(cat $OUT/xy); }
waitfor() { for _ in $(seq "$2"); do texts > $OUT/t; grep -q "isn't responding" $OUT/t && tap "Wait"; grep -qE "$1" $OUT/t && { cat $OUT/t; return 0; }; sleep 3; done; echo "NOT FOUND: $1"; cat $OUT/t; return 1; }
shot() { adb exec-out screencap -p > $OUT/$1.png; }
die() { echo "FAILED: $1"; shot fail; adb logcat -d | grep -E "LocalEngine|python.std|FATAL|E AndroidRuntime" | tail -60; exit 1; }

adb shell settings put global hide_error_dialogs 1; sleep 25      # let the emulator itself settle
adb install -r "$APK" && adb shell pm grant $P android.permission.POST_NOTIFICATIONS
adb logcat -c; T0=$(date +%s); adb shell am start -n $P/.MainActivity
waitfor "تشغيل على هذا الجوال" 20 || die start; shot a_start
tap "تشغيل على هذا الجوال"
waitfor "START" 60 || die engine; echo "engine ready after $(( $(date +%s) - T0 ))s"
tap "START"; waitfor "البوت يعمل" 20 || die running; shot b_running
echo "== screen off + deep sleep for 6 minutes"
adb shell dumpsys deviceidle whitelist +$P; adb shell input keyevent 223; adb shell dumpsys battery unplug; adb shell dumpsys deviceidle force-idle deep; sleep 360
adb shell dumpsys deviceidle get deep; adb shell dumpsys deviceidle unforce; adb shell dumpsys battery reset; adb shell input keyevent 224; adb shell wm dismiss-keyguard; sleep 4
waitfor "يراقب|فتح صفقة|السبريد|ينتظر|أقصى عدد|الصفقات المفتوحة" 10 || die "prices stopped while the screen was off"; shot c_after_sleep
adb shell dumpsys meminfo $P | grep -E "TOTAL PSS|TOTAL:" | head -1; adb shell top -b -n 1 -q -o %CPU,RES,ARGS | grep $P
tap "المختبر"; sleep 2; tap "ابدأ الاختبار"; waitfor "عامل الربح [^|]*[0-9]" 60 || die lab; shot d_lab
tap "XAUUSD S1"; tap "BTCUSD S1"; sleep 4; texts; shot e_report
adb logcat -d | grep -E "FATAL|LocalEngine.*failed|Traceback" && die "errors in log"
echo PHONE OK

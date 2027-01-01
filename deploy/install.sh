#!/usr/bin/env bash
# تثبيت أو تحديث بوت هيثم على Ubuntu/Debian. آمن للتكرار: لا يحذف بياناتك ولا يلمس خدماتك الأخرى.
# Installs or updates Haitham Bot. Safe to run again; never touches other services.
set -euo pipefail
REPO="haitham266/haitham-bot-android-pro"; BRANCH="${HB_BRANCH:-main}"; DIR=/opt/haitham-bot
say() { echo -e "\n\033[1;33m$*\033[0m"; }
die() { echo -e "\n\033[1;31m$*\033[0m"; exit 1; }
[ "$(id -u)" = 0 ] || die "شغّل الأمر مع sudo"

if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
  say "تثبيت Docker..."
  apt-get update -qq && apt-get install -y -qq docker.io docker-compose-v2 || die "تعذر تثبيت Docker. ثبّته يدويًا ثم أعد الأمر"
  systemctl enable --now docker
fi

mkdir -p "$DIR"
if [ -f "$DIR/.env" ]; then
  PORT=$(grep ^HB_PUBLIC_PORT= "$DIR/.env" | cut -d= -f2)
else
  say "المنافذ المستخدمة حاليًا على السيرفر:"
  USED=$(ss -Htln | awk '{print $4}' | sed 's/.*://' | sort -un); echo $USED
  PORT="${HB_PORT:-}"
  if [ -n "$PORT" ]; then
    [[ "$PORT" =~ ^[0-9]+$ ]] || die "رقم المنفذ غير صحيح"
    echo "$USED" | grep -qx "$PORT" && die "المنفذ $PORT مستخدم من برنامج آخر. اختر غيره: HB_PORT=رقم"
  else
    for p in 9555 9556 9557 9558 9559 9655; do echo "$USED" | grep -qx "$p" || { PORT=$p; break; }; done
    [ -n "$PORT" ] || die "لم أجد منفذًا حرًا. حدده بنفسك: HB_PORT=رقم"
  fi
  HOST="${HB_HOST:-$(curl -fsS4 -m 10 https://api.ipify.org || curl -fsS4 -m 10 https://ifconfig.me || true)}"
  [ -n "$HOST" ] || die "تعذر معرفة عنوان السيرفر. أعد الأمر مع HB_HOST=عنوان-IP"
  (umask 077; printf 'HB_PUBLIC_HOST=%s\nHB_PUBLIC_PORT=%s\nHB_TZ_OFFSET=3\n' "$HOST" "$PORT" > "$DIR/.env")
fi

say "تنزيل المشروع..."
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
curl -fsSL "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" | tar xz -C "$TMP" --strip-components=1
rm -rf "$DIR/src.new"; mkdir "$DIR/src.new"; cp -r "$TMP/server" "$TMP/deploy" "$DIR/src.new/"
cp "$DIR/.env" "$DIR/src.new/deploy/.env"
say "بناء البرنامج (عدة دقائق في أول مرة)..."
(cd "$DIR/src.new/deploy" && docker compose -p haitham-bot build)
rm -rf "$DIR/src"; mv "$DIR/src.new" "$DIR/src"
(cd "$DIR/src/deploy" && docker compose -p haitham-bot up -d)

cat > /usr/local/bin/hb <<'H'
#!/usr/bin/env bash
case "${1:-}" in
  pair) docker exec haitham-bot python -m haitham_bot.pair ;;
  status) docker ps --filter name=haitham-bot --format '{{.Names}}  {{.Status}}'; docker stats --no-stream --format 'RAM {{.MemUsage}}  CPU {{.CPUPerc}}' haitham-bot ;;
  logs) docker logs --tail 100 haitham-bot ;;
  restart) docker restart haitham-bot ;;
  backup) f="/root/haitham-bot-$(date +%F-%H%M).tgz"; docker exec haitham-bot python -c "import sqlite3;sqlite3.connect('/data/bot.db').execute('PRAGMA wal_checkpoint(TRUNCATE)')"; (umask 077; docker cp haitham-bot:/data - | gzip > "$f"); echo "$f" ;;
  update) curl -fsSL https://raw.githubusercontent.com/haitham266/haitham-bot-android-pro/main/deploy/install.sh | bash ;;
  *) echo "hb pair | status | logs | restart | backup | update" ;;
esac
H
chmod +x /usr/local/bin/hb

say "انتظار التشغيل..."
for i in $(seq 40); do [ "$(docker inspect -f '{{.State.Health.Status}}' haitham-bot 2>/dev/null)" = healthy ] && break; sleep 3; done
[ "$(docker inspect -f '{{.State.Health.Status}}' haitham-bot)" = healthy ] || { docker logs --tail 30 haitham-bot; die "لم يعمل البرنامج. انسخ الأسطر أعلاه وأرسلها"; }
say "يعمل على المنفذ $PORT. افتح هذا المنفذ (TCP) في جدار حماية السيرفر إن لم يكن مفتوحًا."
say "رمز ربط الجوال:"
hb pair
echo "للحصول على رمز جديد لاحقًا:  sudo hb pair"

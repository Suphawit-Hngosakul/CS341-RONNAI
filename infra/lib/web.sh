# shellcheck shell=bash
# web: build dashboard/ (Vite) แล้ว host บน S3 bucket แยก (static website) ต่อกับ API จริง
# ใช้ผ่าน infra/ronnai_aws.sh เท่านั้น (อาศัยตัวแปรและฟังก์ชันใน ronnai_aws.sh + lib/common.sh + lib/api.sh)
#
# URL ของ API ไม่ได้ฝังตอน build: เว็บอ่าน /config.json ตอนเปิด -> เปลี่ยน API ได้โดยไม่ต้อง build ใหม่
# WEB_SKIP_BUILD=1 = ใช้ dashboard/dist เดิม อัปแค่ config.json + ไฟล์
# bucket เว็บมีแค่ไฟล์หน้าเว็บ (อ่านได้สาธารณะ) ส่วนข้อมูลจริงอยู่ใน bucket ข้อมูลที่ยัง private และเข้าผ่าน API เท่านั้น

web_bucket() { printf '%s' "${WEB_BUCKET:-cs341-ronnai-web-$ACCOUNT_ID}"; }
web_url()    { printf 'http://%s.s3-website-%s.amazonaws.com' "$(web_bucket)" "$REGION"; }

build_web() {
  local dir="$REPO_DIR/$WEB_DIR"
  [[ -f "$dir/package.json" ]] || die "ไม่พบ $WEB_DIR/package.json (ตั้ง WEB_DIR=... ให้ชี้โฟลเดอร์เว็บ)"
  if [[ "$WEB_SKIP_BUILD" == 1 && -f "$dir/dist/index.html" ]]; then
    skip "ไม่ build ใหม่ (WEB_SKIP_BUILD=1) ใช้ $WEB_DIR/dist เดิม"; return 0
  fi
  command -v npm >/dev/null 2>&1 || die "ไม่พบ npm — ติดตั้ง Node.js 18+ ก่อน"
  step "build $WEB_DIR/ (npm)"
  (
    cd "$dir" || exit 1
    if [[ -f package-lock.json ]]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi
    npm run build
  ) || die "build เว็บไม่ผ่าน"
  ok "$WEB_DIR/dist"
}

ensure_web_bucket() {
  local b; b="$(web_bucket)"
  step "S3 static website: $b"
  if aws_ s3api head-bucket --bucket "$b" >/dev/null 2>&1; then
    skip "มี bucket $b แล้ว"
  else
    if [[ "$REGION" == us-east-1 ]]; then
      aws_ s3api create-bucket --bucket "$b" >/dev/null || die "สร้าง bucket $b ไม่ได้"
    else
      aws_ s3api create-bucket --bucket "$b" --create-bucket-configuration "LocationConstraint=$REGION" >/dev/null \
        || die "สร้าง bucket $b ไม่ได้"
    fi
    ok "สร้าง $b"
  fi
  aws_ s3api put-public-access-block --bucket "$b" --public-access-block-configuration \
    'BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=false,RestrictPublicBuckets=false' >/dev/null 2>&1 \
    || warn "ปิด Block Public Access ของ $b ไม่ได้ (lab บล็อกระดับ account?) เว็บอาจขึ้น 403"
  aws_ s3api put-bucket-website --bucket "$b" \
    --website-configuration '{"IndexDocument": {"Suffix": "index.html"}, "ErrorDocument": {"Key": "index.html"}}' \
    || die "เปิด static website hosting ของ $b ไม่ได้"
  printf '%s' "{\"Version\": \"2012-10-17\", \"Statement\": [{\"Sid\": \"PublicReadWebsite\", \"Effect\": \"Allow\", \"Principal\": \"*\", \"Action\": \"s3:GetObject\", \"Resource\": \"arn:aws:s3:::$b/*\"}]}" \
    >"$TMP_DIR/web-policy.json"
  aws_ s3api put-bucket-policy --bucket "$b" --policy "file://$TMP_DIR/web-policy.json" >/dev/null 2>&1 \
    && ok "เปิดอ่านสาธารณะเฉพาะไฟล์เว็บ" || warn "ตั้ง bucket policy อ่านสาธารณะไม่ได้ เว็บจะขึ้น 403"
}

web_deploy() {
  preflight
  local api dist b code
  api="${API_URL:-$(api_url)}"
  [[ -n "$api" ]] || die "ยังไม่มี API ($API_NAME) — รัน './infra/ronnai_aws.sh api' ก่อน"
  build_web
  dist="$REPO_DIR/$WEB_DIR/dist"
  [[ -f "$dist/index.html" ]] || die "ไม่พบ $WEB_DIR/dist/index.html"
  printf '{\n  "apiBaseUrl": "%s",\n  "region": "%s",\n  "deployedAt": "%s"\n}\n' \
    "$api" "$REGION" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >"$dist/config.json"
  ok "config.json -> apiBaseUrl = $api"

  ensure_web_bucket
  b="$(web_bucket)"
  step "อัปไฟล์เว็บ -> s3://$b"
  # assets/ มี hash ในชื่อไฟล์ -> cache นาน, index.html + config.json -> ไม่ cache
  aws_ s3 sync "$dist" "s3://$b" --delete --only-show-errors \
    --exclude index.html --exclude config.json --cache-control 'public, max-age=31536000, immutable' \
    || die "อัปไฟล์เว็บไม่ได้"
  aws_ s3 cp "$dist/index.html" "s3://$b/index.html" --only-show-errors \
    --cache-control no-cache --content-type 'text/html; charset=utf-8' || die "อัป index.html ไม่ได้"
  aws_ s3 cp "$dist/config.json" "s3://$b/config.json" --only-show-errors \
    --cache-control no-cache --content-type application/json || die "อัป config.json ไม่ได้"
  ok "อัปแล้ว"

  WEB_URL="$(web_url)"
  API_URL="$api"
  save_endpoints
  if command -v curl >/dev/null 2>&1; then
    code="$(curl -s -o /dev/null -w '%{http_code}' "$WEB_URL/config.json" || true)"
    if [[ "$code" == 200 ]]; then ok "GET $WEB_URL/config.json -> 200"; else warn "GET $WEB_URL/config.json ได้ $code"; fi
  fi
  step "เสร็จเรียบร้อย"
  printf '  เว็บ: %s\n  API : %s\n' "$WEB_URL" "$api"
}

destroy_web() {   # เรียกจาก destroy หลังยืนยันแล้ว
  local b; b="$(web_bucket)"
  step "ลบ bucket เว็บ"
  if aws_ s3api head-bucket --bucket "$b" >/dev/null 2>&1; then
    aws_ s3 rb "s3://$b" --force >/dev/null && ok "$b" || fail "ลบ $b ไม่ได้"
  else
    skip "ไม่พบ $b"
  fi
}

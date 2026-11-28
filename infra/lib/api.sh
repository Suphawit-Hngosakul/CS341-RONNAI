# shellcheck shell=bash
# api: ไฟล์อ้างอิง (GeoJSON) + serving/ + HTTP API ของหน้าเว็บ   publish: สร้าง serving/ ใหม่ทันที
# ใช้ผ่าน infra/ronnai_aws.sh เท่านั้น (อาศัยตัวแปรและฟังก์ชันใน ronnai_aws.sh + lib/common.sh)
#
# Lambda ronnai-publish-batch / ronnai-api ถูกสร้างโดย deploy (อยู่ใน FUNCS) ไฟล์นี้แค่ต่อ API Gateway ให้
# API Gateway -> Lambda ใช้ resource policy ของ Lambda (เหมือน EventBridge -> start-pipeline) จึงใช้ LabRole ได้

API_RATE_LIMIT="${API_RATE_LIMIT:-10}"     # คำขอต่อวินาที (เฉลี่ย) ทั้ง API
API_BURST_LIMIT="${API_BURST_LIMIT:-20}"   # คำขอพร้อมกันสูงสุดชั่วขณะ

api_id() {   # id ของ HTTP API ชื่อ $API_NAME (ไม่มี -> ว่าง)
  aws_ apigatewayv2 get-apis --query "Items[?Name=='$API_NAME'].ApiId | [0]" --output text 2>/dev/null \
    | tr -d '\r' | grep -v '^None$' || true
}

api_url() {
  local id; id="$(api_id)"
  if [[ -n "$id" ]]; then printf 'https://%s.execute-api.%s.amazonaws.com' "$id" "$REGION"; fi
}

upload_reference() {   # GeoJSON อ้างอิง -> raw/reference/ (publish อ่านจากที่นี่) ไฟล์แรกที่มีอยู่จริงในแต่ละชุดถูกใช้
  step "ไฟล์อ้างอิง -> s3://$BUCKET/raw/reference/"
  local name f found cand
  for name in communities buildings grid_90m; do
    case "$name" in   # (ไม่ใช้ associative array: bash 3.2 ของ macOS ไม่มี)
      communities) cand="gee/communities_voronoi.geojson data/gee/communities.geojson" ;;   # โซน Voronoi จาก GEE
      buildings)   cand="data/gee/buildings.geojson" ;;                                      # อาคาร 3D (แสดงผลเท่านั้น)
      grid_90m)    cand="gee/grid_90m.geojson data/gee/grid_90m.geojson" ;;                  # รูปทรงกริด 90 ม. (gee/ronnai_grid_90m.js)
    esac
    found=""
    for f in $cand; do
      if [[ -f "$REPO_DIR/$f" ]]; then found="$f"; break; fi
    done
    if [[ -n "$found" ]]; then
      aws_ s3 cp "$REPO_DIR/$found" "s3://$BUCKET/raw/reference/$name.geojson" \
        --content-type application/geo+json --only-show-errors || die "อัปโหลด $found ไม่ได้"
      ok "$found -> raw/reference/$name.geojson"
    elif [[ "$name" == communities ]]; then
      warn "ไม่พบขอบเขตชุมชน (gee/communities_voronoi.geojson) แผนที่จะใช้ lat/lon ใน gee/communities_voronoi.csv แทน (ถ้ากรอกไว้)"
    elif [[ "$name" == buildings ]]; then
      warn "ไม่พบ data/gee/buildings.geojson แผนที่จะไม่มีอาคาร 3D"
    else
      warn "ไม่พบ gee/grid_90m.geojson แผนที่จะไม่มีชั้นกริด 90 ม. (export จาก gee/ronnai_grid_90m.js)"
    fi
  done
}

publish_serving() {   # เรียก Lambda publish-batch ตรง ๆ (ขั้นเดียวกับ PublishServing ใน state machine)
  local fn="$NAME_PREFIX-publish-batch" out="$TMP_DIR/publish-out.json" ferr
  step "publish: curated -> s3://$BUCKET/serving/ ($fn)"
  aws_ lambda get-function --function-name "$fn" >/dev/null 2>&1 || die "ไม่พบ $fn — รัน './infra/ronnai_aws.sh deploy' ก่อน"
  ferr="$(aws_ lambda invoke --function-name "$fn" --cli-read-timeout 320 --cli-binary-format raw-in-base64-out \
    --payload "{\"bucket\": \"$BUCKET\"}" "$out" --query FunctionError --output text | tr -d '\r')" \
    || { warn "เรียก $fn ไม่ได้"; return 1; }
  if [[ -n "$ferr" && "$ferr" != None ]]; then
    fail "$(head -c 400 "$out")"
    warn "ดู log: aws logs tail /aws/lambda/$fn --since 10m   (curated ยังว่าง? รัน './infra/ronnai_aws.sh run' ก่อน)"
    return 1
  fi
  ok "$(head -c 300 "$out")"
}

ensure_http_api() {   # HTTP API (route $default -> Lambda api) + CORS + สิทธิ์ให้ API Gateway เรียก Lambda
  local fn="$NAME_PREFIX-api" fn_arn id err
  step "API Gateway (HTTP API): $API_NAME -> $fn"
  fn_arn="$(aws_ lambda get-function --function-name "$fn" --query 'Configuration.FunctionArn' --output text 2>/dev/null | tr -d '\r')" \
    || die "ไม่พบ $fn — รัน './infra/ronnai_aws.sh deploy' ก่อน"
  id="$(api_id)"
  if [[ -z "$id" ]]; then
    # quick create: ได้ integration + route $default + stage $default (auto-deploy) ในคำสั่งเดียว
    id="$(aws_ apigatewayv2 create-api --name "$API_NAME" --protocol-type HTTP --target "$fn_arn" \
      --cors-configuration 'AllowOrigins=*,AllowMethods=GET,OPTIONS,AllowHeaders=*,MaxAge=3600' \
      --query ApiId --output text | tr -d '\r')" || die "สร้าง HTTP API ไม่ได้ (ตรวจสิทธิ์ API Gateway ของ lab)"
    ok "สร้าง $API_NAME ($id)"
  else
    aws_ apigatewayv2 update-api --api-id "$id" \
      --cors-configuration 'AllowOrigins=*,AllowMethods=GET,OPTIONS,AllowHeaders=*,MaxAge=3600' >/dev/null
    skip "มี $API_NAME แล้ว ($id) อัปเดต CORS"
  fi
  if ! err="$(aws_ lambda add-permission --function-name "$fn" --statement-id "apigw-$API_NAME" \
        --action lambda:InvokeFunction --principal apigateway.amazonaws.com \
        --source-arn "arn:aws:execute-api:$REGION:$ACCOUNT_ID:$id/*" 2>&1)"; then
    grep -q ResourceConflictException <<<"$err" || die "ให้สิทธิ์ API Gateway เรียก $fn ไม่ได้: $err"
  fi
  # กันคนกด/บอตยิงถี่จนเปลือง: จำกัดทั้ง API ที่ API_RATE_LIMIT req/s (เกินจะได้ 429 ไม่ถึง Lambda)
  aws_ apigatewayv2 update-stage --api-id "$id" --stage-name '$default' \
    --default-route-settings "ThrottlingRateLimit=$API_RATE_LIMIT,ThrottlingBurstLimit=$API_BURST_LIMIT" >/dev/null \
    && ok "จำกัดอัตรา $API_RATE_LIMIT req/s (burst $API_BURST_LIMIT)" || warn "ตั้ง throttling ของ API ไม่ได้"
  API_URL="https://$id.execute-api.$REGION.amazonaws.com"
  ok "API: $API_URL"
}

save_endpoints() {   # เก็บ URL ไว้ทั้งในเครื่อง (config/endpoints.env, ไม่ขึ้น git) และใน bucket
  local now; now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  if [[ -z "${WEB_URL:-}" ]] && aws_ s3api head-bucket --bucket "$(web_bucket)" >/dev/null 2>&1; then WEB_URL="$(web_url)"; fi
  mkdir -p "$REPO_DIR/config"
  {
    printf '# สร้างโดย ./infra/ronnai_aws.sh (%s)  ไม่ต้อง commit\n' "$now"
    printf 'ACCOUNT_ID=%s\nDATA_BUCKET=%s\nAPI_URL=%s\n' "$ACCOUNT_ID" "$BUCKET" "${API_URL:-$(api_url)}"
    if [[ -n "${WEB_URL:-}" ]]; then printf 'WEB_BUCKET=%s\nWEB_URL=%s\n' "$(web_bucket)" "$WEB_URL"; fi
  } >"$REPO_DIR/config/endpoints.env"
  printf '{"api_url": "%s", "web_url": "%s", "data_bucket": "%s", "region": "%s", "updated_at": "%s"}\n' \
    "${API_URL:-$(api_url)}" "${WEB_URL:-}" "$BUCKET" "$REGION" "$now" >"$TMP_DIR/endpoints.json"
  aws_ s3 cp "$TMP_DIR/endpoints.json" "s3://$BUCKET/config/endpoints.json" \
    --content-type application/json --only-show-errors || warn "เขียน s3://$BUCKET/config/endpoints.json ไม่ได้"
  ok "เก็บ URL ไว้ที่ config/endpoints.env และ s3://$BUCKET/config/endpoints.json"
}

smoke_test_api() {
  command -v curl >/dev/null 2>&1 || return 0
  local code i
  for i in 1 2 3 4 5; do
    code="$(curl -s -o "$TMP_DIR/meta.json" -w '%{http_code}' "$API_URL/meta" || true)"
    [[ "$code" == 200 ]] && { ok "GET $API_URL/meta -> 200"; return 0; }
    sleep $((i * 2))
  done
  warn "GET $API_URL/meta ได้ $code: $(head -c 200 "$TMP_DIR/meta.json" 2>/dev/null)"
}

api_deploy() {
  preflight
  aws_ s3api head-bucket --bucket "$BUCKET" >/dev/null 2>&1 || die "ไม่พบ bucket $BUCKET — รัน setup ก่อน"
  upload_reference
  ensure_http_api
  publish_serving || warn "serving/ ยังไม่พร้อม API จะตอบ 503 จนกว่า pipeline จะผ่าน (แล้ว PublishServing จะสร้างให้เอง)"
  save_endpoints
  smoke_test_api
  printf '\n  ลอง: curl "%s/communities?radius=200"\n  ต่อด้วย: ./infra/ronnai_aws.sh web\n' "$API_URL"
}

publish_only() {
  preflight
  upload_reference
  publish_serving
}

destroy_api() {   # เรียกจาก destroy หลังยืนยันแล้ว (Lambda ถูกลบโดย destroy_pipeline ผ่าน FUNCS)
  local id
  step "ลบ API Gateway"
  id="$(api_id)"
  if [[ -n "$id" ]]; then
    aws_ apigatewayv2 delete-api --api-id "$id" >/dev/null && ok "ลบ $API_NAME ($id)" || fail "ลบ $API_NAME ไม่ได้"
  else
    skip "ไม่พบ $API_NAME"
  fi
  rm -f "$REPO_DIR/config/endpoints.env"
}

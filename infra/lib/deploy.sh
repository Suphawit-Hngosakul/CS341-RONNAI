# shellcheck shell=bash
# deploy: ตาราง trusted + Lambda 7 ตัว + state machine + trigger (S3 -> EventBridge -> start-pipeline)
# ใช้ผ่าน infra/ronnai_aws.sh เท่านั้น (อาศัยตัวแปรที่ตั้งไว้ในไฟล์นั้น)

preflight_deploy() {   # ตรวจเพิ่มสำหรับ deploy (ต้องรัน preflight ก่อน)
  PY="$(find_python)"
  [[ -n "$PY" ]] || die "ไม่พบ python3"
  "$PY" -m pip --version >/dev/null 2>&1 || die "ไม่พบ pip ($PY -m pip)"
  [[ -z "$ROLE_ARN" ]] && ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/LabRole"
  ok "Role: $ROLE_ARN | Runtime: $RUNTIME"
  aws_ s3api head-bucket --bucket "$BUCKET" >/dev/null 2>&1 \
    || die "ไม่พบ bucket $BUCKET — รัน './infra/ronnai_aws.sh setup' ก่อน"
  aws_ iam get-role --role-name "${ROLE_ARN##*/}" >/dev/null 2>&1 \
    || warn "อ่าน role ${ROLE_ARN##*/} ไม่ได้ (อาจไม่มีสิทธิ์อ่าน) จะลองใช้ต่อ ถ้าสร้าง Lambda ไม่ผ่านให้ตรวจชื่อ role"
}

pip_install() {   # pip_install <โฟลเดอร์> <แพ็กเกจ...>  (wheel ของ Lambda: linux x86_64)
  local target="$1"; shift
  "$PY" -m pip install -q --disable-pip-version-check --target "$target" \
    --platform manylinux2014_x86_64 --python-version "$PY_VERSION" --implementation cp \
    --only-binary=:all: "$@" || die "ติดตั้งแพ็กเกจ $* ไม่สำเร็จ (ตรวจอินเทอร์เน็ต)"
}

trim_deps() {     # ตัดของที่ Lambda ไม่ใช้ ให้ขนาดไม่เกินลิมิต 250 MB (ไม่แตะไฟล์ .so)
  find "$1" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
  find "$1" -type d \( -name tests -o -name test \) -prune -exec rm -rf {} + 2>/dev/null || true
  rm -rf "$1/pyarrow/include" "$1/pyarrow/src" 2>/dev/null || true
  find "$1" \( -name '*.pyi' -o -name '*.pyx' -o -name '*.pxd' -o -name '*.pxi' -o -name '*.a' \) -delete 2>/dev/null || true
}

resolve_pandas_layer() {   # LAYER = ARN ของ layer pandas ถ้าใช้ได้ ไม่งั้นว่าง (แพ็ก pandas เอง)
  LAYER=""
  if [[ "$PANDAS_LAYER_ARN" == none ]]; then
    skip "ไม่ใช้ layer (PANDAS_LAYER_ARN=none) แพ็ก pandas + pyarrow เอง"; return 0
  fi
  if aws_ lambda get-layer-version-by-arn --arn "$PANDAS_LAYER_ARN" >/dev/null 2>&1; then
    LAYER="$PANDAS_LAYER_ARN"
    ok "ใช้ layer ${LAYER#*:layer:} (pandas + pyarrow) ให้ validate-batch"
  else
    warn "ใช้ layer $PANDAS_LAYER_ARN ไม่ได้ (ไม่มีเวอร์ชันนี้หรือไม่มีสิทธิ์) จะแพ็ก pandas + pyarrow เองแทน"
  fi
}

build_packages() {
  step "แพ็กเกจ Lambda"
  resolve_pandas_layer
  [[ -d "$REPO_DIR/function" && -d "$REPO_DIR/jobs" && -d "$REPO_DIR/contracts" ]] \
    || die "ไม่พบโฟลเดอร์ function/ jobs/ contracts/ ใน $REPO_DIR (ต้องรันจาก repo)"
  local f
  for f in gee/communities_voronoi.csv sql/curated_merge.sql sql/serving/community_priority.sql \
           jobs/ingest.py jobs/validate_gate.py jobs/verify_curated.py; do
    [[ -f "$REPO_DIR/$f" ]] || die "ไม่พบ $f"
  done
  mkdir -p "$TMP_DIR/light" "$TMP_DIR/heavy" "$TMP_DIR/zips"
  pip_install "$TMP_DIR/light" pyyaml
  ok "ติดตั้ง pyyaml (ชุดเบา)"
  if [[ -z "$LAYER" ]]; then
    pip_install "$TMP_DIR/heavy" pandas pyarrow pyyaml
    trim_deps "$TMP_DIR/heavy"
    ok "ติดตั้ง pandas, pyarrow, pyyaml (ชุดของ validate) ขนาด $(du -sm "$TMP_DIR/heavy" | cut -f1) MB"
  fi
  local spec name dir to mem kind b
  for spec in "${FUNCS[@]}"; do
    IFS=: read -r name dir to mem kind <<<"$spec"
    [[ "$kind" == heavy && -n "$LAYER" ]] && kind=light                  # pandas มาจาก layer แล้ว
    [[ -f "$REPO_DIR/function/$dir/lambda_function.py" ]] || die "ไม่พบ function/$dir/lambda_function.py"
    b="$TMP_DIR/bundle-$name"
    mkdir -p "$b/contracts" "$b/gee" "$b/sql/serving"
    cp -R "$TMP_DIR/$kind/." "$b/"
    cp "$REPO_DIR/function/$dir/lambda_function.py" "$b/"
    cp "$REPO_DIR"/jobs/ingest.py "$REPO_DIR"/jobs/validate_gate.py "$REPO_DIR"/jobs/verify_curated.py "$b/"
    cp "$REPO_DIR"/contracts/*.yaml "$b/contracts/"
    cp "$REPO_DIR"/gee/*.csv "$b/gee/"                                  # master list ของ contract (v3: communities_voronoi.csv)
    cp "$REPO_DIR"/sql/serving/*.sql "$b/sql/serving/"                  # publish-batch: คะแนนความเร่งด่วน
    sed -E "s/cs341-ronnai-[0-9]+/$BUCKET/g" "$REPO_DIR/sql/curated_merge.sql" >"$b/sql/curated_merge.sql"   # LOCATION = bucket ของบัญชีนี้
    "$PY" -c 'import shutil, sys; shutil.make_archive(sys.argv[2], "zip", sys.argv[1])' "$b" "$TMP_DIR/zips/$name"
    ok "$NAME_PREFIX-$name  ($(du -sk "$TMP_DIR/zips/$name.zip" | awk '{printf "%.1f", $1/1024}') MB zip)"
  done
}

deploy_lambdas() {
  step "Lambda ${#FUNCS[@]} ตัว (start-pipeline + 6 ขั้นของ state machine + quarantine-file + api)"
  local spec name dir to mem kind fn key envs zip
  local -a code_new code_upd layers
  envs="Variables={BUCKET=$BUCKET,ATHENA_WORKGROUP=$WORKGROUP,CURATED_DB=$DB_CURATED,TRUSTED_DB=$DB_TRUSTED,STATE_MACHINE_ARN=$(sfn_arn)}"
  for spec in "${FUNCS[@]}"; do
    IFS=: read -r name dir to mem kind <<<"$spec"
    fn="$NAME_PREFIX-$name"
    zip="$TMP_DIR/zips/$name.zip"
    layers=()
    [[ "$kind" == heavy && -n "$LAYER" ]] && layers=(--layers "$LAYER")
    if (( $(du -k "$zip" | cut -f1) < 45 * 1024 )); then                   # อัปเข้า Lambda ตรงได้ (ลิมิต 50 MB)
      code_new=(--zip-file "fileb://$zip"); code_upd=(--zip-file "fileb://$zip")
    else                                                                  # ใหญ่เกิน: พักไว้ใน S3 ก่อน
      key="${PKG_PREFIX}${fn}.zip"
      aws_ s3 cp "$zip" "s3://$BUCKET/$key" --only-show-errors || die "อัปโหลด $fn.zip ไป s3://$BUCKET/$key ไม่ได้"
      code_new=(--code "S3Bucket=$BUCKET,S3Key=$key"); code_upd=(--s3-bucket "$BUCKET" --s3-key "$key")
    fi
    if aws_ lambda get-function --function-name "$fn" >/dev/null 2>&1; then
      aws_ lambda update-function-code --function-name "$fn" "${code_upd[@]}" >/dev/null
      aws_ lambda wait function-updated --function-name "$fn"
      aws_ lambda update-function-configuration --function-name "$fn" --role "$ROLE_ARN" \
        --handler lambda_function.lambda_handler --runtime "$RUNTIME" --timeout "$to" --memory-size "$mem" \
        --environment "$envs" ${layers[@]+"${layers[@]}"} >/dev/null
      aws_ lambda wait function-updated --function-name "$fn"
      ok "อัปเดต $fn"
    else
      aws_ lambda create-function --function-name "$fn" --runtime "$RUNTIME" --role "$ROLE_ARN" \
        --handler lambda_function.lambda_handler "${code_new[@]}" ${layers[@]+"${layers[@]}"} \
        --timeout "$to" --memory-size "$mem" --architectures x86_64 --environment "$envs" >/dev/null \
        || die "สร้าง $fn ไม่ได้ (ตรวจ role $ROLE_ARN และสิทธิ์ Lambda)"
      aws_ lambda wait function-active --function-name "$fn"
      ok "สร้าง $fn"
    fi
  done
}

deploy_state_machine() {
  local name="${SFN_NAME:-$NAME_PREFIX-pipeline}" arn
  arn="$(sfn_arn)"
  step "Step Functions: $name"
  [[ -f "$REPO_DIR/$ASL_FILE" ]] || die "ไม่พบ $ASL_FILE"
  sed -e "s|\${REGION}|$REGION|g" -e "s|\${ACCOUNT_ID}|$ACCOUNT_ID|g" -e "s|\${NAME_PREFIX}|$NAME_PREFIX|g" \
    "$REPO_DIR/$ASL_FILE" >"$TMP_DIR/asl.json"
  if aws_ stepfunctions describe-state-machine --state-machine-arn "$arn" >/dev/null 2>&1; then
    aws_ stepfunctions update-state-machine --state-machine-arn "$arn" \
      --definition "file://$TMP_DIR/asl.json" --role-arn "$ROLE_ARN" >/dev/null \
      || die "อัปเดต state machine $name ไม่ได้"
    ok "อัปเดต $name"
  else
    aws_ stepfunctions create-state-machine --name "$name" --type STANDARD \
      --definition "file://$TMP_DIR/asl.json" --role-arn "$ROLE_ARN" >/dev/null \
      || die "สร้าง state machine $name ไม่ได้ (ตรวจ role $ROLE_ARN และสิทธิ์ Step Functions)"
    ok "สร้าง $name"
  fi
}

enable_trigger() {
  step "EventBridge: ไฟล์ใหม่ใน incoming/ -> เริ่ม execution ของ state machine"
  local cur compact rule="$NAME_PREFIX-incoming-csv" r
  TRIGGER_FRESH=0          # 1 = เพิ่งเปิด notification / สร้างกฎใหม่ (AWS ต้องใช้เวลาสักพักกว่า event จะเริ่มไหล)
  cur="$(aws_ s3api get-bucket-notification-configuration --bucket "$BUCKET" --output json 2>/dev/null || true)"
  compact="${cur//[[:space:]]/}"
  if grep -q 'EventBridgeConfiguration' <<<"$cur"; then
    skip "bucket ส่ง event ไป EventBridge อยู่แล้ว"
  elif [[ -z "$compact" || "$compact" == "{}" ]]; then
    aws_ s3api put-bucket-notification-configuration --bucket "$BUCKET" \
      --notification-configuration '{"EventBridgeConfiguration": {}}' >/dev/null \
      || die "เปิด EventBridge notification ของ bucket ไม่ได้"
    ok "เปิดการส่ง event ของ bucket ไป EventBridge"
    TRIGGER_FRESH=1
  else
    die "bucket มี notification (Lambda/SNS/SQS) ตั้งไว้แล้ว การตั้งใหม่จะเขียนทับของเดิม จึงหยุดไว้ก่อน — เปิด EventBridge เองที่ S3 > bucket > Properties แล้วรันใหม่"
  fi
  printf '%s' "{\"source\": [\"aws.s3\"], \"detail-type\": [\"Object Created\"], \"detail\": {\"bucket\": {\"name\": [\"$BUCKET\"]}, \"object\": {\"key\": [{\"prefix\": \"incoming/\"}]}}}" \
    >"$TMP_DIR/pattern.json"
  aws_ events describe-rule --name "$rule" >/dev/null 2>&1 || TRIGGER_FRESH=1
  aws_ events put-rule --name "$rule" --event-pattern "file://$TMP_DIR/pattern.json" --state ENABLED >/dev/null \
    || die "สร้างกฎ $rule ไม่ได้"
  # EventBridge -> Step Functions ตรง ๆ ต้องใช้ RoleArn ที่ LabRole ไม่ยอม (execution ไม่เริ่มเลย ไม่มี error)
  # จึงยิงเข้า Lambda start-pipeline (ใช้ resource policy) แล้ว Lambda เรียก StartExecution ให้
  local fn="$NAME_PREFIX-start-pipeline" fn_arn err
  fn_arn="$(aws_ lambda get-function --function-name "$fn" --query 'Configuration.FunctionArn' --output text | tr -d '\r')"
  if ! err="$(aws_ lambda add-permission --function-name "$fn" --statement-id "events-$rule" \
        --action lambda:InvokeFunction --principal events.amazonaws.com \
        --source-arn "arn:aws:events:$REGION:$ACCOUNT_ID:rule/$rule" 2>&1)"; then
    grep -q ResourceConflictException <<<"$err" || die "ให้สิทธิ์กฎ $rule เรียก $fn ไม่ได้: $err"
  fi
  aws_ events put-targets --rule "$rule" --targets "Id=1,Arn=$fn_arn" >/dev/null \
    || die "ผูกกฎ $rule กับ $fn ไม่ได้"
  ok "กฎ $rule -> $fn -> $(sfn_arn)"
  aws_ lambda remove-permission --function-name "$NAME_PREFIX-check-batch" --statement-id "events-$rule" >/dev/null 2>&1 || true

  step "ลบกฎ EventBridge ของแบบเดิม (Lambda ต่อกันเอง) ถ้ามี"
  for r in "${OLD_CHAIN_RULES[@]}"; do delete_rule "$NAME_PREFIX-$r"; done
}

drop_old_trusted_tables() {   # v3: ตาราง trusted แบบ v2 (มี buffer_m) ต้อง DROP ก่อน CREATE ใหม่ (ลบแค่ใน Glue ไฟล์ใน S3 อยู่ครบ)
  local s cols
  for s in lst ndvi buildings; do
    cols="$(aws_ glue get-table --database-name "$DB_TRUSTED" --name "$s" \
      --query 'Table.StorageDescriptor.Columns[].Name' --output text 2>/dev/null | tr -d '\r' || true)"
    if [[ " $cols " == *" buffer_m "* || ( -n "$cols" && " $cols " != *" period "* ) ]]; then
      aws_ glue delete-table --database-name "$DB_TRUSTED" --name "$s" >/dev/null \
        && warn "ลบตาราง $DB_TRUSTED.$s แบบ v2 (buffer_m) แล้วสร้างใหม่เป็น v3 (radius_m + period) ข้อมูลใน S3 ไม่ถูกลบ" \
        || warn "ลบตาราง $DB_TRUSTED.$s แบบ v2 ไม่ได้ ให้ DROP TABLE เองใน Athena"
    fi
  done
}

create_trusted_tables() {   # CREATE EXTERNAL TABLE + MSCK REPAIR จาก glue_trusted.sql (แทนชื่อ bucket ให้ตรงบัญชี)
  step "ตาราง trusted (Glue) จาก $TRUSTED_SQL"
  if [[ ! -f "$REPO_DIR/$TRUSTED_SQL" ]]; then
    warn "ไม่พบ $TRUSTED_SQL ข้ามขั้นนี้ (ตั้ง TRUSTED_SQL=... ได้) — ต้องสร้างตาราง trusted เองก่อน Lambda จะ MERGE ได้"; return 0
  fi
  drop_old_trusted_tables
  mkdir -p "$TMP_DIR/trusted"
  "$PY" "$SQL_SPLIT" statements "$REPO_DIR/$TRUSTED_SQL" "$TMP_DIR/trusted" --keep CREATE MSCK >/dev/null \
    || { warn "แยก SQL ไม่สำเร็จ ข้ามขั้นนี้"; return 0; }   # เอาเฉพาะ CREATE (ตาราง) และ MSCK (โหลด partition) ข้าม SELECT ตรวจผล
  local f bad=0 label
  for f in "$TMP_DIR"/trusted/*.sql; do
    label="$(tr -d '\r' <"$f" | tr -s ' \n' ' ' | cut -c1-70)"
    if run_athena_file "$f"; then ok "$label"; else fail "$label"; bad=1; fi
  done
  if (( bad )); then
    warn "สร้างตาราง trusted ไม่สำเร็จบางส่วน (ตรวจ database $DB_TRUSTED, workgroup $WORKGROUP และสิทธิ์ Athena/Glue)"
  fi
  warn "ถ้ามีตาราง trusted เดิมที่ไม่มีคอลัมน์ batch_id อยู่แล้ว CREATE ... IF NOT EXISTS จะไม่แก้ให้ ต้อง DROP แล้วรันใหม่"
}

deploy() {
  preflight
  preflight_deploy
  create_trusted_tables
  build_packages
  deploy_lambdas
  deploy_state_machine
  enable_trigger
  step "เสร็จเรียบร้อย"
  printf '%s\n' \
    "  Flow อัตโนมัติ: incoming/<source>_<year>.csv -> Step Functions $(sfn_arn)" \
    "                  CheckBatch -> IngestBatch -> ValidateBatch -> TransformCurated -> VerifyCurated -> PublishServing" \
    "  ต่อด้วย: ./infra/ronnai_aws.sh view   (สร้างตาราง curated + view curated_*)" \
    "  รันทั้ง pipeline: ./infra/ronnai_aws.sh run   (อัปโหลด data/gee_$YEAR/ ทั้ง 3 แหล่ง แล้วรอดูผลแต่ละขั้น)" \
    "  API + เว็บ: ./infra/ronnai_aws.sh api แล้ว ./infra/ronnai_aws.sh web" \
    "  ไฟล์ซ้ำ (เคยสำเร็จแล้ว) จะถูกย้ายไป s3://$BUCKET/quarantine/duplicate/ (โดย $NAME_PREFIX-quarantine-file) และ execution จบที่ AlreadyProcessed" \
    "  ไฟล์ชื่อผิด/ไม่มี contract จะถูกย้ายไป s3://$BUCKET/quarantine/rejected/ และ execution จบที่ FileRejected" \
    "  ดูทีละขั้น: Step Functions console > $NAME_PREFIX-pipeline > execution > Graph view" \
    "  ดู log ของ Lambda: aws logs tail /aws/lambda/$NAME_PREFIX-check-batch --since 10m"
}

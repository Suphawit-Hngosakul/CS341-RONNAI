"""ตรวจโครง infra/state_machine.asl.json (Issue #18) โดยไม่ต้องใช้ AWS

- JSON ถูกต้อง, Next/Default ทุกตัวชี้ไป state ที่มีจริง, ทุก state เดินถึงได้จาก StartAt
- Task ทั้ง 6 ชี้ไป Lambda ที่ infra/ronnai_aws.sh deploy สร้าง (FUNCS) ตามลำดับ check -> ingest -> validate -> transform -> verify -> publish
- ค่า status ที่ Choice ใช้ ต้องเป็นค่าที่ Lambda คืนจริง (ดูจากโค้ดใน function/)
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASL = ROOT / "infra" / "state_machine.asl.json"
DEPLOY = ROOT / "infra" / "ronnai_aws.sh"


def load():
    return json.loads(ASL.read_text(encoding="utf-8"))


def targets(state):
    out = [state.get("Next"), state.get("Default")]
    out += [c["Next"] for c in state.get("Choices", [])]
    out += [c["Next"] for c in state.get("Catch", [])]
    return [t for t in out if t]


def test_all_targets_exist_and_reachable():
    d = load()
    states = d["States"]
    assert d["StartAt"] in states
    for name, st in states.items():
        for t in targets(st):
            assert t in states, f"{name} -> {t} ไม่มี state นี้"
    seen, todo = set(), [d["StartAt"]]
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo += targets(states[n])
    assert seen == set(states), f"state ที่เดินไปไม่ถึง: {set(states) - seen}"


def test_tasks_call_deployed_lambdas_in_order():
    d = load()
    funcs = re.findall(r'^\s+"([a-z-]+):[a-z_]+_function:', DEPLOY.read_text(encoding="utf-8"), re.M)
    assert funcs[0] == "start-pipeline"                                     # ตัวเริ่ม execution (ไม่อยู่ใน state machine)
    funcs = funcs[1:]
    assert funcs[-2:] == ["quarantine-file", "api"]                         # ไม่อยู่บนทางหลัก: (#32) ไฟล์ซ้ำ/ชื่อผิด, API ของเว็บ
    funcs = funcs[:-2]
    assert funcs == ["check-batch", "ingest-batch", "validate-batch", "transform-batch", "verify-batch",
                     "publish-batch"]
    order, n = [], d["StartAt"]
    while n:
        st = d["States"][n]
        if st["Type"] == "Task":
            order.append(st["Resource"].rsplit(":function:", 1)[1].replace("${NAME_PREFIX}-", ""))
            n = st["Next"]
        elif st["Type"] == "Choice":                                      # ทางหลัก (happy path) ของไฟล์ชุมชน
            n = st["Default"] if n == "IsGridFile" else st["Choices"][0]["Next"]
        else:
            n = None
    assert order == funcs


def test_tasks_retry_and_catch():
    for name, st in load()["States"].items():
        if st["Type"] == "Task":
            assert st.get("Retry"), f"{name} ไม่มี Retry"
            assert any("States.ALL" in c["ErrorEquals"] for c in st.get("Catch", [])), f"{name} ไม่มี Catch"


def test_choice_values_are_real_lambda_statuses():
    src = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "function").glob("*/lambda_function.py"))
    src += (ROOT / "jobs" / "validate_gate.py").read_text(encoding="utf-8")   # PASSED/PARTIAL มาจาก gate
    for name, st in load()["States"].items():
        for c in st.get("Choices", []):
            assert f'"{c["StringEquals"]}"' in src, f"{name}: ไม่มี Lambda ไหนคืน status {c['StringEquals']}"


def test_placeholders_are_only_the_ones_deploy_fills():
    assert set(re.findall(r"\$\{([A-Z_]+)\}", ASL.read_text(encoding="utf-8"))) == {"REGION", "ACCOUNT_ID", "NAME_PREFIX"}


def test_duplicate_and_rejected_go_through_quarantine_file():
    """(#32) ALREADY_PROCESSED / REJECTED ต้องผ่าน QuarantineFile ก่อนจบที่ AlreadyProcessed / FileRejected"""
    st = load()["States"]
    nxt = {c["StringEquals"]: c["Next"] for c in st["IsNewFile"]["Choices"]}
    assert nxt["ALREADY_PROCESSED"] == nxt["REJECTED"] == "QuarantineFile"
    q = st["QuarantineFile"]
    assert q["Resource"].endswith(":function:${NAME_PREFIX}-quarantine-file")
    after = st[q["Next"]]
    assert {c["StringEquals"]: c["Next"] for c in after["Choices"]} == {"ALREADY_PROCESSED": "AlreadyProcessed"}
    assert after["Default"] == "FileRejected"


def test_start_function_execution_name():
    import importlib.util
    spec = importlib.util.spec_from_file_location("start_fn", ROOT / "function" / "start_function" / "lambda_function.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    name = m.execution_name("incoming/lst_2026.csv", "0b1c2d3e-aaaa-bbbb-cccc-1234567890ab")
    assert name == "lst_2026-csv-0b1c2d3e-aaaa-bbbb-cccc-1234567890ab"
    assert len(m.execution_name("incoming/" + "x" * 200 + ".csv", "e" * 36)) <= 80


def test_start_function_ignores_folder_marker():
    import importlib.util
    spec = importlib.util.spec_from_file_location("start_fn2", ROOT / "function" / "start_function" / "lambda_function.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert not m.should_start("incoming/")                               # object โฟลเดอร์ที่ setup สร้าง
    assert not m.should_start("incoming/readme.txt")
    assert m.should_start("incoming/lst_2026.csv")
    out = m.lambda_handler({"id": "x", "detail": {"bucket": {"name": "b"}, "object": {"key": "incoming/"}}})
    assert out["status"] == "IGNORED"                                    # ไม่เรียก Step Functions เลย


# ---------------------------------------------------------------- zone_type (#33)
def _transform():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "transform_fn", ROOT / "function" / "transform_function" / "lambda_function.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_transform_zone_check_passes_when_all_sources_match():
    tf = _transform()
    rows = [{"source": s, "zone_type": "polygon_r150"} for s in tf.SOURCES]
    zones, problems = tf.zone_problems(rows)
    assert problems == [] and zones == {s: ["polygon_r150"] for s in tf.SOURCES}


def test_transform_zone_check_catches_old_point_rows_and_mismatch():
    tf = _transform()
    _, problems = tf.zone_problems([{"source": "lst", "zone_type": "polygon_r150"},
                                    {"source": "ndvi", "zone_type": None},          # แถวเวอร์ชันจุดค้าง
                                    {"source": "buildings", "zone_type": "polygon_r200"}])
    assert any("ndvi" in p for p in problems) and any("ต่างกัน" in p for p in problems)


def test_transform_zone_sql_covers_all_sources_and_year():
    tf = _transform()
    sql = tf.zone_type_sql("ronnai_trusted", 2026)
    assert all(f"ronnai_trusted.{s} WHERE year = 2026" in sql for s in tf.SOURCES)


def test_grid_file_skips_transform_and_goes_to_publish():
    """grid (กริด 90 ม.) ไม่ผูกกับชุมชน: validate ผ่าน -> PublishServing ตรง ส่วน source อื่นไป TransformCurated"""
    st = load()["States"]
    assert {c["Next"] for c in st["IsValid"]["Choices"]} == {"IsGridFile"}
    g = st["IsGridFile"]
    assert g["Choices"] == [{"Variable": "$.source", "StringEquals": "grid", "Next": "PublishServing"}]
    assert g["Default"] == "TransformCurated"
    assert (ROOT / "contracts" / "grid.yaml").is_file()

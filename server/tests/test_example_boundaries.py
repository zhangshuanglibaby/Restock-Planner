"""让仓库中每一份边界 CSV 都通过真正导入接口复核规则。"""  # 不仅检查生成脚本，还检查实际保存的夹具。
import pytest  # 用参数化给每个独立批次提供清晰的失败定位。
from test_example_full_chain import ROOT, submit_files  # 重用四份磁盘文件的真实 multipart 上传。
from test_sku_decisions import login  # 经登录接口取得 cookie 和 CSRF。


@pytest.mark.parametrize(("case", "risk", "units", "warning"), [  # PRD T01–T15 逐行定义验收预期。
    ("T01", "存在断货风险", 18, None),  # 交期前库存不足。
    ("T02", "库存偏紧", 14, None),  # 覆盖等于交期。
    ("T03", "需要补货", 8, None),  # 覆盖超过交期但尚未达到备货目标。
    ("T04", "需要补货", 6, None),  # 覆盖交期后仍需补足备货目标。
    ("T05", "存在断货风险", 18, None),  # 不计旧在途，按现货缺口计算。
    ("T06", "存在断货风险", 18, None),
    ("T07", "存在断货风险", 18, None),
    ("T08", "需要补货", 5, "INFERRED_ZERO_SALES_DAYS"),  # 已在售无成交日补零。
    ("T09", "需要补货", 4, "INFERRED_ZERO_SALES_DAYS"),  # 六个有成交日，其余八天补零。
    ("T10", "均值参考性弱", None, "ZERO_SALES"),  # 零销量不产生确定建议。
    ("T11", "存在断货风险", 18, "STOCKOUT_DAYS"),  # 断货日不进入均值。
    ("T12", "需人工核查", None, "SPECIAL_SALE_STATUS"),  # 特殊状态阻断建议。
    ("T13", "存在断货风险", 26, None),  # 零库存合法且可计算。
    ("T14", "需人工核查", None, "MISSING_INVENTORY"),  # 缺库存行与零库存不同。
    ("T15", "存在断货风险", 18, None),  # 历史在途不产生提示。
])  # 所有预期来自规则而非应用中固定的 SKU 输出。
def test_repository_prd_boundary_sets(client, case: str, risk: str, units: int | None, warning: str | None):  # 每例创建独立批次。
    headers = login(client)  # 导入需真实会话和防伪头。
    directory = ROOT / "boundaries" / case  # 读取项目交付的可编辑四份 CSV。
    assert submit_files(client, headers, directory, path="/api/import-batches/validate")["valid"] is True  # 首先核对预检。
    batch = submit_files(client, headers, directory)["batch_id"]  # 正式导入四份文件。
    decision = client.get(f"/api/batches/{batch}/skus/DEMO-BASE").json()["data"]  # 按实际批次查详情。
    assert decision["rule_version"] == "5"  # 三列供应商统一使用 v5 备货目标规则。
    assert (decision["risk"], decision["recommendation_units"]) == (risk, units)  # 核验各案例真正计算的风险与建议。
    if warning is not None:  # 某些边界还必须解释异常原因。
        assert warning in {item["code"] for item in decision["warnings"]}  # 防止忽略缺行或特殊状态。


@pytest.mark.parametrize(("case", "units", "warning"), [  # 三个额外边界是独立的四文件批次。
    ("B01-deadline", 18, None),  # 备货目标包含交期后的七天。
    ("B02-exhaustion", 18, None),  # 库存耗尽按原始现货计算。
    ("B03-precision", 20, None),  # 上架七天十五件按原始分数计算。
])  # 追加边界不更改 PRD 主要案例口径。
def test_repository_extra_boundary_sets(client, case: str, units: int, warning: str | None):  # 从磁盘文件实际上传。
    headers = login(client)  # 用登录令牌完成受保护上传。
    batch = submit_files(client, headers, ROOT / "boundaries" / case)["batch_id"]  # 每组四份文件独立导入。
    detail = client.get(f"/api/batches/{batch}/skus/DEMO-BASE").json()["data"]  # 查询确定性规则。
    assert detail["rule_version"] == "5"  # 额外边界同样固定备货目标规则。
    assert detail["risk"] == "存在断货风险" and detail["recommendation_units"] == units  # 精度影响建议，在途不影响结果。
    if warning is not None:  # 需要的额外提示不得丢失。
        assert warning in {item["code"] for item in detail["warnings"]}  # 提示来自当前真实记录。
    if case == "B03-precision":  # 展示值绝不反过来参与计算。
        assert detail["average_daily_units_raw"] == "15/7" and detail["coverage_days_raw"] == "56/15"  # 保留原始分数。


def test_repository_t16_two_batches_keep_old_result_and_review(client):  # 两批相同 SKU 只能各用自己的原始数据。
    headers = login(client)  # 同一操作者先后导入两个真实夹具。
    folder = ROOT / "boundaries" / "T16"  # 根目录是旧批次四文件。
    old = submit_files(client, headers, folder)["batch_id"]  # 旧批建议十八件。
    saved = client.get(f"/api/batches/{old}/skus/DEMO-BASE").json()["data"]  # 保存旧批次计算值。
    assert saved["rule_version"] == "5" and saved["risk"] == "存在断货风险" and saved["recommendation_units"] == 18  # 确认旧批基准。
    review = client.post(f"/api/batches/{old}/skus/DEMO-BASE/reviews", headers={**headers, "Idempotency-Key": "disk-t16-old"}, json={"action": "confirm"})  # 旧批次留下独立复核。
    assert review.status_code == 200  # 成功记录才可检查隔离。
    new = submit_files(client, headers, folder / "new")["batch_id"]  # 相同 SKU 导入新批次且自动切换。
    later = client.get(f"/api/batches/{new}/skus/DEMO-BASE").json()["data"]  # 查询新批次独立事实。
    assert later["risk"] == "需要补货" and later["recommendation_units"] == 6  # 改变库存使规则结果变化。
    assert later["review_history"] == []  # 复核不能穿透批次边界。
    assert client.get(f"/api/batches/{old}/skus/DEMO-BASE").json()["data"]["recommendation_units"] == saved["recommendation_units"]  # 旧批次原建议不变。
    assert client.get(f"/api/batches/{old}/skus/DEMO-BASE").json()["data"]["review_history"][0]["id"] == review.json()["data"]["id"]  # 旧复核仍能回看。


@pytest.mark.parametrize(("case", "inventory"), [  # 目录名保留历史标识；输入已改为三列交期契约。
    ("V3-plan-40", 40),
    ("V3-plan-late-60", 40),
    ("V3-plan-deadline", 40),
    ("V3-plan-exhaustion", 40),
    ("V3-plan-unknown", 40),
    ("V3-plan-expired", 40),
    ("V3-plan-after-H", 40),
    ("V3-off-40", 40),
    ("V3-off-equal-R", 50),
    ("V3-off-equal-H", 120),
    ("V3-off-above-H", 121),
    ("V3-off-rescue-30", 40),
])  # A=10、L=2 时以上库存均满足 C>L，参考量为零件。
def test_repository_historical_named_boundary_sets_use_v5_stock_target(client, case: str, inventory: int):  # 历史命名夹具按 v5 备货目标规则验收。
    headers = login(client)  # 上传和详情使用真实登录会话。
    directory = ROOT / "boundaries" / case  # 从夹具读取四份 CSV。
    assert submit_files(client, headers, directory, path="/api/import-batches/validate")["valid"] is True  # 三列供应商预检通过。
    batch = submit_files(client, headers, directory)["batch_id"]  # 正式导入而非直接调用规则函数。
    detail = client.get(f"/api/batches/{batch}/skus/DEMO-BASE").json()["data"]  # 查询数据库持久化批次的决策。
    assert detail["rule_version"] == "5"  # 不再按排期分叉版本。
    assert detail["inventory_units"] == inventory  # 夹具库存原样进入计算。
    assert detail["lead_time_days"] == 2 and detail["stock_days"] == 7 and detail["target_days"] == 9  # 目标期等于交期与备货天数之和。
    expected_units = max(0, 90 - inventory)
    assert detail["recommendation_units"] == expected_units  # Q=max(0,ceil(10*(2+7)-I))。
    assert detail["risk"] == ("库存充足" if inventory >= 90 else "需要补货")  # 风险使用交期及备货目标分档。
    assert "OFF_SCHEDULE" not in {item["code"] for item in detail["warnings"]}  # 任意基准日均可计算。
    assert not {"is_order_day", "next_order_date", "plan_start_date", "order_cycle_days"} & detail.keys()  # 响应不暴露采购排期。
    confirmed = client.post(f"/api/batches/{batch}/skus/DEMO-BASE/reviews", headers={**headers, "Idempotency-Key": f"disk-{case}-stock-target"}, json={"action": "confirm"})  # 默认备货目标可确认。
    assert confirmed.status_code == 200 and confirmed.json()["data"]["final_units"] == expected_units  # 确认量采用当前建议。

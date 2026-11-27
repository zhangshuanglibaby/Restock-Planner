import os  # 在安全测试中模拟越界硬链接。
import pytest
import app.main as main_module
from pathlib import Path  # 通过测试临时目录隔离 Markdown 原文。
from fastapi.testclient import TestClient  # 从真实 HTTP 层执行资料维护验收。
from sqlalchemy.orm import Session  # 使用独立测试库记录确认持久化字段。
from app.main import create_app  # 模拟重新创建的服务应用。
from app.config import get_settings  # 将本次测试的允许目录显式指向隔离区域。
from app.db import engine  # 使用已配置的独立测试 schema。
from app.models import Document  # 检查文件标识异常时的拒绝路径。
from test_sku_decisions import login  # 复用真实登录和 CSRF 请求头。


@pytest.fixture(autouse=True)
def defer_index_worker(monkeypatch):
    # Isolate file/security tests from slow remote embeddings; search tests exercise the worker.
    monkeypatch.setattr(main_module, "launch_build", lambda *args: None)


CATEGORIES = ("replenishment_policy", "supplier_constraints", "size_rules", "exception_handling")  # 旧客户端的四种资料类别仍然可用。


def test_upload_validation_and_auto_build(client: TestClient, tmp_path: Path, monkeypatch):
    from app.search import drain_builds
    from test_search import FakeEmbeddings
    settings = get_settings()
    previous = settings.document_dir
    settings.document_dir = tmp_path / "knowledge"
    fake = FakeEmbeddings()
    client.app.state.embedding_provider = fake
    launches = []
    monkeypatch.setattr(main_module, "launch_build", lambda provider, dimensions: launches.append((provider, dimensions)))
    try:
        headers = login(client)
        with TestClient(client.app, base_url="http://localhost:8000") as anonymous:
            assert anonymous.post("/api/documents/upload", headers={"Origin": "http://localhost:8000"}, files={"file": ("safe.md", b"ok")}).status_code == 401
        assert client.post("/api/documents/upload", headers={"Origin": "http://localhost:8000"}, files={"file": ("safe.md", b"ok")}).status_code == 403
        for name, payload in (("bad.txt", b"ok"), ("../escape.md", b"ok"), ("bad.md", b"\xff"), ("oversize.md", b"x" * (256 * 1024 + 1))):
            assert client.post("/api/documents/upload", headers=headers, files={"file": (name, payload)}).status_code == 422
        assert launches == []
        response = client.post("/api/documents/upload", headers=headers, files={"file": ("policy.md", "# 交期\n核对供应商".encode())})
        assert response.status_code == 200, response.text
        row = response.json()["data"]
        assert row["category"] == "general" and row["title"] == "policy" and row["index_status"] == "queued"
        task_id = row["index_build_id"]
        assert launches and client.get("/api/documents/reindex/current").json()["data"]["id"] == task_id
        assert client.get(f"/api/documents/reindex/{task_id}").json()["data"]["status"] == "queued"
        drain_builds(fake, settings.embedding_dimensions)
        assert client.get(f"/api/documents/reindex/{task_id}").json()["data"]["status"] == "updated"
        assert client.get(f"/api/documents/{row['id']}").json()["data"]["active_index_version"] == 1
        update = client.put(f"/api/documents/{row['id']}", headers=headers, json={"content": "# 交期\n新规则"}).json()["data"]
        assert update["index_status"] == "queued" and update["index_build_id"] != task_id
        assert client.get("/api/documents/search", params={"q": "核对供应商"}).json()["data"]["items"] == []
        fake.mode = "dimension"
        drain_builds(fake, settings.embedding_dimensions)
        assert client.get(f"/api/documents/reindex/{update['index_build_id']}").json()["data"]["status"] == "failed"
        assert client.get("/api/documents/search", params={"q": "核对供应商"}).json()["data"]["items"] == []
        fake.mode = "ok"
        retry = client.post("/api/documents/reindex", headers=headers).json()["data"]
        assert retry["status"] == "queued"
        drain_builds(fake, settings.embedding_dimensions)
        assert client.get(f"/api/documents/reindex/{retry['id']}").json()["data"]["status"] == "updated"
        assert client.get(f"/api/documents/{row['id']}").json()["data"]["active_index_version"] == 2
    finally:
        from sqlalchemy import delete
        from app.models import DocumentChunk, IndexBuild
        with Session(engine) as db:
            if "row" in locals():
                db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == row["id"]))
                db.execute(delete(Document).where(Document.id == row["id"]))
                db.execute(delete(IndexBuild).where(IndexBuild.id.in_(tuple(item for item in (locals().get("task_id"), locals().get("update", {}).get("index_build_id"), locals().get("retry", {}).get("id")) if item is not None))))
                db.commit()
        settings.document_dir = previous


def test_four_categories_paging_edit_and_restart(client: TestClient, tmp_path: Path):
    settings = get_settings()  # 使用本轮服务配置。
    previous_root = settings.document_dir  # 测试结束恢复原来的允许目录。
    settings.document_dir = tmp_path / "knowledge"  # 原文只会写进独立临时目录。
    try:  # 不污染其他测试的资料路径。
        headers = login(client)  # 取得已认证会话和 CSRF 头。
        rows = []  # 保存由服务器生成的资料编号。
        for category in CATEGORIES:  # 对四种资料分别提交真实的 Markdown 原文。
            response = client.post("/api/documents", headers=headers, json={"category": category, "title": f"{category} 说明", "content": f"# {category}\n初稿"})  # 客户端没有文件名字段。
            assert response.status_code == 200, response.text  # 新资料必须可登记。
            data = response.json()["data"]  # 读取完整的版本与状态字段。
            assert data["category"] == category and data["text_version"] == 1  # 分类和文本版本都是真实值。
            assert data["index_status"] == "queued" and data["active_index_version"] is None  # 未建立索引不能声称已更新。
            rows.append(data)  # 后续逐项检查正文与分页。
        first_page = client.get("/api/documents", params={"page_size": 2}).json()  # 查询第一页的两篇资料。
        second_page = client.get("/api/documents", params={"page": 2, "page_size": 2}).json()  # 查询剩余两篇资料。
        assert first_page["meta"]["total"] == second_page["meta"]["total"] == 4  # 分页总数为四篇。
        assert len(first_page["data"]["items"]) == len(second_page["data"]["items"]) == 2  # 每页恰好两篇。
        assert all("content" not in item for item in first_page["data"]["items"])  # 列表不复制整篇正文。
        assert {item["id"] for item in first_page["data"]["items"] + second_page["data"]["items"]} == {item["id"] for item in rows}  # 全部四篇都可访问。
        for row in rows:  # 每一类都要能够更新为新版本。
            target = f"/api/documents/{row['id']}"  # 使用服务器返回的数据库资料 ID。
            assert client.get(target).json()["data"]["content"] == row["content"]  # 编辑前可读取初稿。
            revised = client.put(target, headers=headers, json={"content": f"# {row['category']}\n修订正文"})  # 真实编辑操作不触发模型 API。
            assert revised.status_code == 200, revised.text  # 更新必须成功。
            result = revised.json()["data"]  # 分别核对原文版本和索引版本。
            assert result["text_version"] == 2 and result["index_status"] == "queued"  # 文本改变但索引尚未重建。
            assert result["active_index_version"] is None and result["updated_at"] >= row["updated_at"]  # 不产生虚假的已激活版本。
            assert {key: value for key, value in result.items() if key != "index_build_id"} == client.get(target).json()["data"]  # 刚保存的原文能读回。
        with TestClient(create_app(), base_url="http://localhost:8000") as restarted:  # 重新创建应用模拟服务重启后读取。
            repeated = login(restarted)  # 新会话也能访问已提交资料。
            saved = restarted.get(f"/api/documents/{rows[0]['id']}")  # 通过数据库与落盘原文读取修订版。
            assert saved.status_code == 200 and saved.json()["data"]["text_version"] == 2  # 数据不会仅保存在旧客户端内存中。
            assert saved.json()["data"]["content"].endswith("修订正文")  # 新会话读取真实修订正文。
        assert len(list(settings.document_dir.glob("*.md"))) == 4  # 四篇原文各有一个受控 Markdown 文件。
    finally:  # 恢复其他测试使用的资料目录。
        settings.document_dir = previous_root  # 不把临时目录带入后续测试。


def test_default_category_keeps_existing_categories(client: TestClient, tmp_path: Path):  # 无分类创建默认通用，旧资料不迁移。
    settings = get_settings()
    previous_root = settings.document_dir
    settings.document_dir = tmp_path / "knowledge"
    try:
        headers = login(client)
        legacy = client.post("/api/documents", headers=headers, json={"category": CATEGORIES[0], "title": "旧资料", "content": "# 旧政策"})
        assert legacy.status_code == 200, legacy.text
        created = client.post("/api/documents", headers=headers, json={"title": "新资料", "content": "# 通用规则"})
        assert created.status_code == 200, created.text
        data = created.json()["data"]
        assert data["category"] == "general"
        assert data["text_version"] == 1 and data["active_index_version"] is None
        assert data["index_status"] == "queued"
        assert client.get(f"/api/documents/{data['id']}").json()["data"]["category"] == "general"
        assert client.get(f"/api/documents/{legacy.json()['data']['id']}").json()["data"]["category"] == CATEGORIES[0]
        with Session(engine) as db:
            assert db.get(Document, data["id"]).category == "general"
            assert db.get(Document, legacy.json()["data"]["id"]).category == CATEGORIES[0]
    finally:
        settings.document_dir = previous_root


def test_index_version_preserved_and_noop_edit(client: TestClient, tmp_path: Path):  # 验证编辑保留已激活索引且不改写相同正文。
    settings = get_settings()  # 读取当前服务配置。
    previous_root = settings.document_dir  # 保存原配置供清理。
    settings.document_dir = tmp_path / "knowledge"  # 使用隔离的 Markdown 目录。
    try:  # 确保配置总能恢复。
        headers = login(client)  # 写请求需要当前会话 CSRF。
        created = client.post("/api/documents", headers=headers, json={"category": CATEGORIES[0], "title": "测试政策", "content": "旧版"}).json()["data"]  # 创建未建立索引的原文。
        with Session(engine) as db:  # 模拟后续重建任务已成功激活版本 1。
            row = db.get(Document, created["id"])  # 查找唯一资料记录。
            row.active_index_version = 1  # 旧索引指向版本 1。
            row.index_status = "updated"  # 明确记录索引曾经更新。
            db.commit()  # 使 HTTP 层能读到旧激活状态。
        result = client.put(f"/api/documents/{created['id']}", headers=headers, json={"content": "新版"}).json()["data"]  # 保存新的资料正文。
        assert result["text_version"] == 2 and result["active_index_version"] == 1  # 旧索引仍可被后续任务使用。
        assert result["index_status"] == "queued"  # 不把旧索引误标为已经包含新版。
        unchanged = client.put(f"/api/documents/{created['id']}", headers=headers, json={"content": "新版"}).json()["data"]  # 重复保存同一正文。
        assert unchanged["text_version"] == 2 and unchanged["index_status"] == "queued"  # 无变化不产生虚假版本。
        for status, error in (("building", None), ("failed", "索引构建失败"), ("updated", None)):  # 模拟后续任务分别写入三种明确状态。
            with Session(engine) as db:  # 不调用模型，仅验证状态契约对外可见。
                row = db.get(Document, created["id"])  # 读取需要展示的同一资料。
                row.index_status = status  # 后续索引任务负责这些真实状态迁移。
                row.index_error = error  # 构建失败时保留可辨识的错误原因。
                db.commit()  # 状态持久化后再通过 HTTP 查询。
            displayed = client.get(f"/api/documents/{created['id']}").json()["data"]  # 客户端需要识别不同索引阶段。
            assert displayed["index_status"] == status and displayed["index_error"] == error  # 不混淆构建中、失败和已更新。
            assert displayed["active_index_version"] == 1  # 每种状态仍显式保留旧激活版本。
        with Session(engine) as db:  # 模拟后续重建失败留下的错误状态。
            row = db.get(Document, created["id"])  # 指向已经持久化的资料。
            row.index_status = "failed"  # 资料当前索引构建失败。
            row.index_error = "旧任务失败"  # 错误只属于旧版本的尝试。
            db.commit()  # 状态持久化后再执行新的编辑。
        revised = client.put(f"/api/documents/{created['id']}", headers=headers, json={"content": "再修订"}).json()["data"]  # 新正文进入待重建。
        assert revised["text_version"] == 3 and revised["index_status"] == "queued"  # 新修改不冒充已经完成索引。
        assert revised["active_index_version"] == 1 and revised["index_error"] is None  # 旧激活版本保留，旧错误清空。
    finally:  # 恢复前一次资料目录。
        settings.document_dir = previous_root  # 保持测试隔离。


def test_invalid_inputs_auth_and_file_escape(client: TestClient, tmp_path: Path):  # 验证身份、无效路径及过大正文拒绝。
    settings = get_settings()  # 使用实际应用配置。
    previous_root = settings.document_dir  # 保存原配置用于恢复。
    settings.document_dir = tmp_path / "knowledge"  # 只允许临时资料目录。
    sentinel = tmp_path / "outside.md"  # 准备位于允许区域之外的哨兵文件。
    sentinel.write_text("安全原文", encoding="utf-8")  # 确认越界不会更改该文件。
    try:  # 在同一测试内覆盖各种越界输入。
        with TestClient(client.app, base_url="http://localhost:8000") as anonymous:  # 使用不带 cookie 的独立客户端。
            assert anonymous.get("/api/documents").status_code == 401  # 匿名不能列出资料。
            assert anonymous.post("/api/documents", headers={"Origin": "http://localhost:8000"}, json={"category": CATEGORIES[0], "title": "匿名", "content": "无权"}).status_code == 401  # 匿名不能创建。
        headers = login(client)  # 后续覆盖已认证但非法的输入。
        for category in ("../../outside.md", "unknown"):  # 路径文本和未知类别均不合法。
            assert client.post("/api/documents", headers=headers, json={"category": category, "title": "坏分类", "content": "正文"}).status_code == 422  # 不生成文件。
        assert client.post("/api/documents", headers=headers, json={"category": CATEGORIES[0], "title": "过大", "content": "中" * 90000}).status_code == 422  # UTF-8 字节数超过上限。
        created = client.post("/api/documents", headers=headers, json={"category": CATEGORIES[0], "title": "正确", "content": "完整正文"}).json()["data"]  # 创建可编辑资料。
        target = f"/api/documents/{created['id']}"  # 使用服务器生成的编号。
        assert client.get("/api/documents/999999999").status_code == 404  # 不存在 ID 返回 404。
        assert client.get("/api/documents/0").status_code == 404  # 无效的非正资料 ID 不会落到文件系统。
        assert client.put("/api/documents/999999999", headers=headers, json={"content": "新"}).status_code == 404  # 不存在 ID 不创建新文件。
        for bad in ("abc", "..", "-1"):  # 非数字路径和无效数字都不能解析成磁盘路径。
            assert client.get(f"/api/documents/{bad}").status_code in (404, 422)  # 接口只接受数据库编号。
        assert client.put(target, headers={"Origin": "http://localhost:8000"}, json={"content": "越权"}).status_code == 403  # 缺 CSRF 不可修改。
        with TestClient(client.app, base_url="http://localhost:8000") as anonymous:  # 再次验证对已有资料的匿名写入。
            assert anonymous.put(target, headers={"Origin": "http://localhost:8000"}, json={"content": "匿名修改"}).status_code == 401  # 已知 ID 也不允许匿名覆盖。
        assert client.put(target, headers=headers, json={"content": "中" * 90000}).status_code == 422  # 超大修改不影响已存原文。
        assert client.get(target).json()["data"]["content"] == "完整正文"  # 拒绝非法修改后仍能读取旧版本。
        assert client.put(target, headers=headers, json={"content": "路径", "file_name": "../outside.md"}).status_code == 422  # 客户端不能提供文件路径。
        with Session(engine) as db:  # 即使登记记录错误也必须拒绝越界访问。
            row = db.get(Document, created["id"])  # 取受控资料记录。
            original_name = row.file_name  # 保存真实文件名以便恢复。
            row.file_name = "../outside.md"  # 模拟数据库中遭到污染的路径标识。
            db.commit()  # 使 HTTP 层看到异常标识。
        assert client.get(target).status_code == 503  # 原文读取不访问上层文件。
        assert client.put(target, headers=headers, json={"content": "覆盖外部"}).status_code == 503  # 更新不写入上层文件。
        with Session(engine) as db:  # 恢复受控资料标识以测试软链接。
            row = db.get(Document, created["id"])  # 查找先前登记的记录。
            row.file_name = original_name  # 重新指向受控原文。
            db.commit()  # 提交恢复结果。
        (settings.document_dir / original_name).unlink()  # 删除本轮测试创建的原文文件。
        (settings.document_dir / original_name).symlink_to(sentinel)  # 模拟目录内文件被换成指向外部的软链接。
        assert client.get(target).status_code == 503  # 不跟随链接读取外部文件。
        assert client.put(target, headers=headers, json={"content": "覆盖外部"}).status_code == 503  # 不覆盖链接目标。
        (settings.document_dir / original_name).unlink()  # 删除伪造的软链接以验证硬链接场景。
        os.link(sentinel, settings.document_dir / original_name)  # 模拟原文文件与外部文件共享同一 inode。
        assert client.get(target).status_code == 503  # 即使没有路径穿越，硬链接也不应泄漏外部文件。
        assert client.put(target, headers=headers, json={"content": "覆盖硬链接"}).status_code == 503  # 不接受覆写硬链接登记文件。
        assert sentinel.read_text(encoding="utf-8") == "安全原文"  # 允许区域外内容保持原样。
    finally:  # 清理配置污染。
        settings.document_dir = previous_root  # 后续测试使用原本资料目录。

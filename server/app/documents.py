import os  # 通过目录文件描述符限制原文读写范围。
from pathlib import Path  # 将允许的资料目录作为显式配置。
import stat  # 只允许普通 Markdown 文件而不读取设备或管道。
from uuid import uuid4  # 为每篇资料生成不可预测的文件标识。
from fastapi import HTTPException  # 将无效输入和存储故障转换为 HTTP 错误。
from pydantic import BaseModel, ConfigDict, Field, field_validator  # 拒绝额外字段并限制正文体积。
from sqlalchemy.orm import Session  # 在原文文件和登记信息间维护版本一致性。
from app.models import Document  # 使用唯一资料登记记录保存版本和索引状态。


CATEGORIES = frozenset({"general", "replenishment_policy", "supplier_constraints", "size_rules", "exception_handling"})  # 保留旧类别兼容历史资料；新建默认通用。
MAX_MARKDOWN_BYTES = 256 * 1024  # 单篇正文限制为 256 KiB 的 UTF-8 原文。


class DocumentCreate(BaseModel):  # 新增资料时仅接收类别、标题和 Markdown 正文。
    model_config = ConfigDict(extra="forbid")  # 客户端不允许指定文件路径、版本或索引状态。
    category: str = Field(default="general", max_length=40)  # 省略类别时归入通用，旧客户端仍可传原类别。
    title: str = Field(min_length=1, max_length=120)  # 保留业务可读标题。
    content: str  # 正文按 UTF-8 字节数验证，避免中文绕过体积限制。

    @field_validator("category")  # 兼容旧客户端的四种类别及通用类别。
    @classmethod  # 验证函数属于模型类。
    def valid_category(cls, value: str) -> str:  # 排除未知资料类别。
        if value not in CATEGORIES:  # 无效类别不进入数据库。
            raise ValueError("资料类别不合法")  # 由统一异常处理返回 422。
        return value  # 保持外部输入原样。

    @field_validator("title")  # 不允许只有空格的标题。
    @classmethod  # 验证函数属于模型类。
    def valid_title(cls, value: str) -> str:  # 消除意外前后空白。
        if not value.strip():  # 空白标题没有展示意义。
            raise ValueError("标题不能为空")  # 由统一异常处理返回 422。
        return value.strip()  # 标题不参与任何文件路径。

    @field_validator("content")  # 校验原文体积和非法代理字符。
    @classmethod  # 验证函数属于模型类。
    def valid_content(cls, value: str) -> str:  # 不修改原文换行或空白。
        try:  # Python 字符串可能包含不能编码为 UTF-8 的孤立代理字符。
            size = len(value.encode("utf-8"))  # 按真实落盘字节数限制正文。
        except UnicodeError as error:  # 非 UTF-8 原文不写入 Markdown 文件。
            raise ValueError("正文必须是有效的 UTF-8 文本") from error  # 返回可理解的输入错误。
        if size > MAX_MARKDOWN_BYTES:  # 中文等多字节字符也严格遵守上限。
            raise ValueError("Markdown 正文不能超过 256 KiB")  # 拒绝超大正文。
        return value  # 保存提交的原文而不是重写 Markdown。


class DocumentUpdate(BaseModel):  # 编辑仅变更正文，不允许绕过分类或索引流程。
    model_config = ConfigDict(extra="forbid")  # 拒绝路径、版本及状态等客户端伪造字段。
    content: str  # 原文为唯一可编辑字段。
    @field_validator("content")  # 更新正文遵守新增资料的相同体积要求。
    @classmethod  # 验证函数属于模型类。
    def valid_content(cls, value: str) -> str:  # 复用现成的原文验证实现。
        return DocumentCreate.valid_content(value)  # 不允许超大或非法 UTF-8 正文。


def document_data(row: Document, *, include_content: bool = False) -> dict:  # 列表和详情共享版本及索引状态字段。
    data = {"id": row.id, "category": row.category, "title": row.title, "text_version": row.text_version, "active_index_version": row.active_index_version, "index_status": row.index_status, "index_error": row.index_error, "updated_at": row.updated_at.isoformat(), "created_at": row.created_at.isoformat()}  # 索引版本为空表示从未激活。
    if include_content:  # 正文只在详情和写入响应中返回。
        data["content"] = row.content  # 已提交的数据库正文和磁盘文件必须一致。
    return data  # 不暴露内部文件标识和磁盘路径。


def document_directory(root: Path) -> int:  # 获取受控资料目录本身的文件描述符。
    root = root.absolute()  # 将相对配置固定到运行时工作目录。
    if root.is_symlink() or any(parent.is_symlink() for parent in root.parents):  # 禁止指定目录及其父目录的软链接将读写转移到其他区域。
        raise HTTPException(status_code=503, detail="资料目录不可用")  # 防止根目录软链接逃逸。
    try:  # 首次写入时创建服务端指定目录。
        root.mkdir(parents=True, exist_ok=True)  # 用户输入永不进入目录名。
        if root.is_symlink() or not root.is_dir():  # 创建前后都拒绝被替换为软链接的根目录。
            raise HTTPException(status_code=503, detail="资料目录不可用")  # 不打开意外指向的区域。
        return os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)  # 后续文件操作只通过已打开的目录进行。
    except OSError as error:  # 不把磁盘路径泄漏给 API 客户端。
        raise HTTPException(status_code=503, detail="资料目录不可用") from error  # 拒绝继续读写。


def checked_file_name(row: Document) -> str:  # 即使数据库记录被错误修改也不解释成任意路径。
    name = row.file_name  # 文件名只应由服务端首次生成。
    if len(name) != 35 or not name.endswith(".md") or any(char not in "0123456789abcdef" for char in name[:-3]):  # 限制为 32 位十六进制和固定扩展名。
        raise HTTPException(status_code=503, detail="资料文件标识无效")  # 拒绝绝对路径、相对路径和越界名称。
    return name  # 安全文件名可以在目录句柄内使用。


def read_markdown(directory: int, row: Document) -> None:  # 读取真实 Markdown 并核对已提交的正文。
    try:  # 不跟随被替换成链接的文件。
        descriptor = os.open(checked_file_name(row), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)  # 拒绝跟随链接且不在管道上阻塞。
        with os.fdopen(descriptor, "rb") as source:  # 只读取受控目录中的真实文件。
            info = os.fstat(source.fileno())  # 从已打开的句柄检查文件真实类型与链接数。
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:  # 拒绝特殊文件及可能指向目录外同一 inode 的硬链接。
                raise HTTPException(status_code=503, detail="资料原文不是独立普通文件")  # 不读取越界硬链接或设备。
            content = source.read(MAX_MARKDOWN_BYTES + 1)  # 限制磁盘读取体积，避免损坏文件占用过多内存。
        if content != row.content.encode("utf-8"):  # 文件和已提交版本不一致时不返回误导性的正文。
            raise HTTPException(status_code=503, detail="资料原文与登记版本不一致")  # 运维需修复文件和数据库一致性。
    except OSError as error:  # 文件缺失或软链接都视为存储不可用。
        raise HTTPException(status_code=503, detail="资料原文不可用") from error  # 不读取受控目录之外的内容。


def replace_markdown(directory: int, name: str, content: str, *, new: bool = False) -> None:  # 使用同目录临时文件原子替换原文。
    temporary = f".{uuid4().hex}.tmp"  # 临时名同样仅由后端生成。
    try:  # 写入完成前不触碰已生效的原文件。
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)  # 禁止覆盖已有临时文件或跟随链接。
        with os.fdopen(descriptor, "wb") as target:  # 关闭句柄时安全释放资源。
            target.write(content.encode("utf-8"))  # 只写已经通过上限验证的原文。
            target.flush()  # 将 Python 缓冲区写入文件。
            os.fsync(target.fileno())  # 确保数据在替换前落盘。
        if new:  # 新增不能覆盖现有资料文件。
            os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)  # 独占创建目标名称，碰撞时失败。
            os.unlink(temporary, dir_fd=directory)  # 删除仅供写入使用的临时文件。
        else:  # 已存在的资料只能在数据库锁保护下更新。
            os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)  # 原子切换完整的新正文。
        os.fsync(directory)  # 持久化目录项变化。
    except OSError as error:  # 文件故障时不提交版本更新。
        raise HTTPException(status_code=503, detail="资料原文保存失败") from error  # 不输出实际文件系统路径。
    finally:  # 写入、链接或替换失败时移除残留临时文件。
        try:  # 尝试清理当前请求专属的临时文件。
            os.unlink(temporary, dir_fd=directory)  # 文件已改名时不存在，忽略即可。
        except FileNotFoundError:  # 成功替换后的正常情况。
            pass  # 无需额外清理。


def save_document(db: Session, root: Path, row: Document, previous: str | None, enqueue=None) -> None:  # 文件先写，随后提交与其对应的数据库版本。
    directory = document_directory(root)  # 锁定可信目录句柄供整个写入过程使用。
    created = False  # 仅在本次请求确实创建文件后允许回滚删除。
    try:  # 即使文件名不合法也必须释放目录句柄。
        name = checked_file_name(row)  # 拒绝任何可被解释为路径的异常文件标识。
        if previous is not None:  # 编辑前确保磁盘仍是上一次已提交的原文。
            original = row.content  # 暂时用旧版本核对磁盘文件。
            row.content = previous  # 恢复 ORM 字段以供校验函数比对。
            try:  # 即使核对失败也保持待写入的 ORM 内容。
                read_markdown(directory, row)  # 文件损坏或被替换时拒绝覆盖。
            finally:  # 不改变调用者要提交的正文。
                row.content = original  # 后续只写已经验证的新版本。
        replace_markdown(directory, name, row.content, new=previous is None)  # 将当前 ORM 正文写入允许区域。
        created = previous is None  # 独占创建成功后才拥有删除该文件的资格。
        try:  # 数据库提交失败时尽力恢复旧磁盘版本。
            if enqueue is not None:
                enqueue(db)  # 与正文版本在同一事务排队；提交失败不会留下孤立任务。
            db.commit()  # 成功后正文版本和排队状态同时对外可见。
        except Exception:  # 保证未提交的资料不会被误认为当前版本。
            if created:  # 新增失败时只移除本请求确认建立的文件。
                os.unlink(name, dir_fd=directory)  # 不涉及目录之外的文件。
            else:  # 更新失败时恢复提交前的原文。
                replace_markdown(directory, name, previous)  # 回滚磁盘镜像以匹配数据库旧记录。
            raise  # 保留真实数据库故障供运维处理。
    except OSError as error:  # 文件故障时不提交版本更新。
        raise HTTPException(status_code=503, detail="资料原文保存失败") from error  # 不输出实际路径或系统异常。
    finally:  # 请求结束后释放资料目录句柄。
        os.close(directory)  # 不跨请求共享文件描述符。

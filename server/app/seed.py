from sqlalchemy import select  # 用查询判断演示账号是否已存在。
from sqlalchemy.dialects.postgresql import insert  # 使用数据库级冲突处理保证并发幂等。
from app.db import SessionLocal  # 获取独立初始化数据库会话。
from app.models import User  # 使用用户表模型。
from app.security import password_hasher  # 使用与登录相同的 Argon2 算法。


def main() -> None:  # 显式运行一次演示账号初始化。
    with SessionLocal.begin() as db:  # 保证插入在一个事务中完成。
        exists = db.scalar(select(User.id).where(User.username == "admin"))  # 已存在则保持原账号与密码不变。
        if exists is None:  # 首次初始化才计算并保存哈希。
            statement = insert(User).values(username="admin", password_hash=password_hasher.hash("123456"), role="admin", is_active=True).on_conflict_do_nothing(index_elements=["username"])  # 并发执行也不创建重复账号。
            db.execute(statement)  # 将新账号写入当前事务。
    print("演示账号已就绪")  # 不在日志中输出密码或哈希。


if __name__ == "__main__":  # 只有执行初始化命令时才写入账号。
    main()  # 不在正常启动或导入模块时暗中修改数据库。

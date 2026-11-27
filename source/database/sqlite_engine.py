"""SQLite engine 与 session 管理。

支持按不同文件路径创建 engine:
    get_engine(db_path)      同一路径全局共享一个 engine(附带 WAL/外键 PRAGMA)
    session_scope(db_path)   绑定指定库文件的事务上下文,
                             正常退出 commit, 异常 rollback, 最终 close
不传 db_path 时使用默认库 DATABASE_ROOT_DIR/app.db。
"""
from __future__ import annotations

import os
from collections.abc import Generator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from config.database_settings import DATABASE_ROOT_DIR
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

# 默认 SQLite 数据库文件路径
SQLITE_DATABASE_PATH = os.path.join(DATABASE_ROOT_DIR, "app.db")


def _set_sqlite_pragma(dbapi_connection, connection_record) -> None:
    """每个新连接上启用外键约束与 WAL 模式。"""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.close()


def _normalize(db_path: str | os.PathLike[str]) -> str:
    """路径归一化为绝对路径字符串, 保证同一路径命中同一份缓存。"""
    return str(Path(db_path).resolve())


@lru_cache(maxsize=None)
def get_engine(db_path: str | os.PathLike[str]) -> Engine:
    """按文件路径创建 engine; 同一路径只创建一次, 全局复用。

    自动创建父目录, 并在每个新连接上启用 WAL 与外键约束。
    """
    path = Path(_normalize(db_path))
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{path}", echo=False)
    event.listen(engine, "connect", _set_sqlite_pragma)
    return engine


@lru_cache(maxsize=None)
def _get_session_factory(db_path: str) -> sessionmaker:
    # expire_on_commit=False: commit 后对象属性仍可访问, 便于在 session 外读取
    return sessionmaker(bind=get_engine(db_path), expire_on_commit=False)


@contextmanager
def session_scope(
    db_path: str | os.PathLike[str] | None = None,
) -> Generator[Session, None, None]:
    """提供事务作用域: 正常退出时 commit, 异常时 rollback, 最终关闭 session。

    :param db_path: 库文件路径, 省略时使用默认库 SQLITE_DATABASE_PATH
    """
    path = _normalize(db_path) if db_path is not None else SQLITE_DATABASE_PATH
    session = _get_session_factory(path)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
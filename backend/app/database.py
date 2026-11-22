from collections.abc import Generator
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from app.config import settings

connect_args = {}
if settings.DATABASE_URL.startswith("sqlite"):
    connect_args["check_same_thread"] = False

engine = create_engine(
    settings.DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,
)

if settings.DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

def _ensure_issue_analysis_content_digest(conn) -> None:
    """Add the nullable digest column to existing analysis tables once."""
    inspector = inspect(conn)
    if "issue_analyses" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("issue_analyses")}
    if "source_content_digest" not in columns:
        conn.execute(text(
            "ALTER TABLE issue_analyses ADD COLUMN source_content_digest VARCHAR(64)"
        ))
    if "triage_source" not in columns:
        conn.execute(text(
            "ALTER TABLE issue_analyses ADD COLUMN triage_source VARCHAR(50) DEFAULT 'ai_langgraph'"
        ))
    if "field_provenance" not in columns:
        json_type = "JSONB" if engine.dialect.name == "postgresql" else "JSON"
        conn.execute(text(
            f"ALTER TABLE issue_analyses ADD COLUMN field_provenance {json_type}"
        ))

def _ensure_code_chunk_rag_columns(conn) -> None:
    """Add nullable RAG metadata columns to existing code_chunks table once."""
    inspector = inspect(conn)
    if "code_chunks" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("code_chunks")}
    if "source_type" not in columns:
        conn.execute(text(
            "ALTER TABLE code_chunks ADD COLUMN source_type VARCHAR(50) DEFAULT 'code'"
        ))
    if "document_id" not in columns:
        conn.execute(text(
            "ALTER TABLE code_chunks ADD COLUMN document_id VARCHAR(100)"
        ))
    if "source_url" not in columns:
        conn.execute(text(
            "ALTER TABLE code_chunks ADD COLUMN source_url VARCHAR(500)"
        ))
    if "chunk_metadata" not in columns:
        json_type = "JSONB" if engine.dialect.name == "postgresql" else "JSON"
        conn.execute(text(
            f"ALTER TABLE code_chunks ADD COLUMN chunk_metadata {json_type}"
        ))

def _ensure_code_chunk_embedding_columns(conn) -> None:
    """Add nullable incremental indexing and embedding metadata columns to code_chunks once."""
    inspector = inspect(conn)
    if "code_chunks" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("code_chunks")}
    if "file_hash" not in columns:
        conn.execute(text(
            "ALTER TABLE code_chunks ADD COLUMN file_hash VARCHAR(64)"
        ))
        try:
            conn.execute(text("CREATE INDEX ix_code_chunks_file_hash ON code_chunks (file_hash)"))
        except Exception:
            pass
    if "embedding_provider" not in columns:
        conn.execute(text(
            "ALTER TABLE code_chunks ADD COLUMN embedding_provider VARCHAR(50) DEFAULT 'local'"
        ))
    if "embedding_model" not in columns:
        conn.execute(text(
            "ALTER TABLE code_chunks ADD COLUMN embedding_model VARCHAR(100)"
        ))
    if "embedding_dim" not in columns:
        conn.execute(text(
            "ALTER TABLE code_chunks ADD COLUMN embedding_dim INTEGER DEFAULT 128"
        ))
    if "embedding_version" not in columns:
        conn.execute(text(
            "ALTER TABLE code_chunks ADD COLUMN embedding_version VARCHAR(30) DEFAULT '1.0'"
        ))


def _ensure_conversation_tables(conn) -> None:
    """Ensures conversation and message tables and indexes exist idempotently."""
    inspector = inspect(conn)
    tables = inspector.get_table_names()
    json_type = "JSONB" if engine.dialect.name == "postgresql" else "JSON"
    timestamp_type = "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "TIMESTAMP"

    if "conversations" not in tables:
        if engine.dialect.name == "sqlite":
            conn.execute(text("""
                CREATE TABLE conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    repository_id INTEGER REFERENCES repositories(id) ON DELETE CASCADE,
                    title VARCHAR(255) NOT NULL DEFAULT 'New Conversation',
                    created_at TIMESTAMP NOT NULL,
                    updated_at TIMESTAMP NOT NULL
                )
            """))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_conversations_id ON conversations (id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_conversations_user_id ON conversations (user_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_conversations_repository_id ON conversations (repository_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_conversations_updated_at ON conversations (updated_at)"))
        else:
            conn.execute(text(f"""
                CREATE TABLE IF NOT EXISTS conversations (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    repository_id INTEGER REFERENCES repositories(id) ON DELETE CASCADE,
                    title VARCHAR(255) NOT NULL DEFAULT 'New Conversation',
                    created_at {timestamp_type} NOT NULL,
                    updated_at {timestamp_type} NOT NULL
                )
            """))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_conversations_user_id ON conversations (user_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_conversations_repository_id ON conversations (repository_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_conversations_updated_at ON conversations (updated_at)"))

    if "chat_messages" not in tables:
        if engine.dialect.name == "sqlite":
            conn.execute(text(f"""
                CREATE TABLE chat_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    role VARCHAR(20) NOT NULL,
                    content TEXT NOT NULL,
                    message_metadata {json_type},
                    created_at TIMESTAMP NOT NULL
                )
            """))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_messages_id ON chat_messages (id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_messages_conversation_id ON chat_messages (conversation_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_messages_created_at ON chat_messages (created_at)"))
        else:
            conn.execute(text(f"""
                CREATE TABLE IF NOT EXISTS chat_messages (
                    id SERIAL PRIMARY KEY,
                    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    role VARCHAR(20) NOT NULL,
                    content TEXT NOT NULL,
                    message_metadata {json_type},
                    created_at {timestamp_type} NOT NULL
                )
            """))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_messages_conversation_id ON chat_messages (conversation_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_messages_created_at ON chat_messages (created_at)"))


def migrate_user_ownership() -> None:
    """Migrate older databases to per-user repository ownership and uniqueness."""
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table in ("repositories", "ingestion_jobs"):
            if table not in inspector.get_table_names():
                continue
            columns = {column["name"] for column in inspector.get_columns(table)}
            if "user_id" not in columns:
                if engine.dialect.name == "sqlite":
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE"))
                else:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE"))
                conn.execute(text(f"CREATE INDEX ix_{table}_user_id ON {table} (user_id)"))
        # Existing installations had shared repositories and no owner field.
        # Preserve them under the first account created; later accounts start empty.
        first_user_id = conn.execute(text("SELECT id FROM users ORDER BY id LIMIT 1")).scalar()
        if first_user_id is not None:
            conn.execute(
                text("UPDATE repositories SET user_id = :user_id WHERE user_id IS NULL"),
                {"user_id": first_user_id},
            )
            conn.execute(
                text("UPDATE ingestion_jobs SET user_id = :user_id WHERE user_id IS NULL"),
                {"user_id": first_user_id},
            )

        if "repositories" in inspector.get_table_names():
            # Older schemas made GitHub repositories globally unique, which prevented
            # another account from independently adding the same public repository.
            repo_indexes = {item["name"]: item for item in inspector.get_indexes("repositories")}
            for index in repo_indexes.values():
                if index.get("unique") and index.get("column_names") in (["github_repo_id"], ["full_name"]):
                    conn.execute(text(f'DROP INDEX "{index["name"]}"'))

            current_indexes = {item["name"] for item in inspect(conn).get_indexes("repositories")}
            scoped_indexes = (
                ("uq_repositories_user_github_repo_id", "github_repo_id"),
                ("uq_repositories_user_full_name", "full_name"),
            )
            for index_name, column in scoped_indexes:
                if index_name not in current_indexes:
                    conn.execute(text(
                        f'CREATE UNIQUE INDEX "{index_name}" ON repositories (user_id, "{column}")'
                    ))
            current_indexes = {item["name"] for item in inspect(conn).get_indexes("repositories")}
            for column in ("github_repo_id", "full_name"):
                index_name = f"ix_repositories_{column}"
                if index_name not in current_indexes:
                    conn.execute(text(
                        f'CREATE INDEX "{index_name}" ON repositories ("{column}")'
                    ))

        if "issue_analyses" in inspector.get_table_names():
            analysis_columns = {
                column["name"] for column in inspector.get_columns("issue_analyses")
            }
            json_type = "JSONB" if engine.dialect.name == "postgresql" else "JSON"
            timestamp_type = "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "TIMESTAMP"
            for column_name in ("issue_facts", "repository_evidence", "assumptions"):
                if column_name not in analysis_columns:
                    conn.execute(text(
                        f"ALTER TABLE issue_analyses ADD COLUMN {column_name} {json_type} NOT NULL DEFAULT '[]'"
                    ))
            if "priority_rationale" not in analysis_columns:
                conn.execute(text(
                    "ALTER TABLE issue_analyses ADD COLUMN priority_rationale TEXT"
                ))
            if "repository_index_status" not in analysis_columns:
                conn.execute(text(
                    "ALTER TABLE issue_analyses ADD COLUMN repository_index_status VARCHAR(30)"
                ))
            if "repository_indexed_at" not in analysis_columns:
                conn.execute(text(
                    f"ALTER TABLE issue_analyses ADD COLUMN repository_indexed_at {timestamp_type}"
                ))
            _ensure_issue_analysis_content_digest(conn)

        _ensure_code_chunk_rag_columns(conn)
        _ensure_code_chunk_embedding_columns(conn)
        _ensure_conversation_tables(conn)


def init_fts_index(target=None, rebuild: bool = True) -> bool:
    """
    Initializes SQLite FTS5 external content virtual table `code_chunks_fts`
    and synchronization triggers for code_chunks.
    Safe and idempotent.
    If the target database dialect is not SQLite, returns False without making changes.
    """
    if target is None:
        target = engine

    # Resolve dialect
    bind = target
    if hasattr(target, "bind") and target.bind is not None:
        bind = target.bind
    elif hasattr(target, "get_bind"):
        bind = target.get_bind()
    elif hasattr(target, "engine"):
        bind = target.engine

    dialect_name = getattr(bind, "dialect", None)
    dialect_name = getattr(dialect_name, "name", "")
    if dialect_name != "sqlite":
        return False

    def _execute_ddl(connection):
        connection.execute(text("""
            CREATE VIRTUAL TABLE IF NOT EXISTS code_chunks_fts USING fts5(
                file_path,
                content,
                content='code_chunks',
                content_rowid='id',
                tokenize='unicode61'
            )
        """))
        connection.execute(text("""
            CREATE TRIGGER IF NOT EXISTS code_chunks_fts_ai AFTER INSERT ON code_chunks BEGIN
              INSERT INTO code_chunks_fts(rowid, file_path, content) VALUES (new.id, new.file_path, new.content);
            END;
        """))
        connection.execute(text("""
            CREATE TRIGGER IF NOT EXISTS code_chunks_fts_ad AFTER DELETE ON code_chunks BEGIN
              INSERT INTO code_chunks_fts(code_chunks_fts, rowid, file_path, content) VALUES('delete', old.id, old.file_path, old.content);
            END;
        """))
        connection.execute(text("""
            CREATE TRIGGER IF NOT EXISTS code_chunks_fts_au AFTER UPDATE ON code_chunks BEGIN
              INSERT INTO code_chunks_fts(code_chunks_fts, rowid, file_path, content) VALUES('delete', old.id, old.file_path, old.content);
              INSERT INTO code_chunks_fts(rowid, file_path, content) VALUES (new.id, new.file_path, new.content);
            END;
        """))
        if rebuild:
            connection.execute(text("INSERT INTO code_chunks_fts(code_chunks_fts) VALUES('rebuild')"))

    if hasattr(target, "execute") and (hasattr(target, "commit") or hasattr(target, "rollback")):
        _execute_ddl(target)
        if hasattr(target, "commit"):
            try:
                target.commit()
            except Exception:
                pass
    else:
        with bind.begin() as conn:
            _execute_ddl(conn)
    return True


def drop_fts_index(target=None) -> bool:
    """Drops the SQLite FTS5 table and triggers if present."""
    if target is None:
        target = engine

    bind = target
    if hasattr(target, "bind") and target.bind is not None:
        bind = target.bind
    elif hasattr(target, "get_bind"):
        bind = target.get_bind()
    elif hasattr(target, "engine"):
        bind = target.engine

    dialect_name = getattr(bind, "dialect", None)
    dialect_name = getattr(dialect_name, "name", "")
    if dialect_name != "sqlite":
        return False

    def _execute_drop(connection):
        connection.execute(text("DROP TRIGGER IF EXISTS code_chunks_fts_ai"))
        connection.execute(text("DROP TRIGGER IF EXISTS code_chunks_fts_ad"))
        connection.execute(text("DROP TRIGGER IF EXISTS code_chunks_fts_au"))
        connection.execute(text("DROP TABLE IF EXISTS code_chunks_fts"))

    if hasattr(target, "execute") and (hasattr(target, "commit") or hasattr(target, "rollback")):
        _execute_drop(target)
        if hasattr(target, "commit"):
            try:
                target.commit()
            except Exception:
                pass
    else:
        with bind.begin() as conn:
            _execute_drop(conn)
    return True


def _ensure_code_chunks_fts(conn, rebuild: bool = False) -> None:
    """Creates the SQLite FTS5 table and triggers if not already present."""
    if conn.dialect.name != "sqlite":
        return
    inspector = inspect(conn)
    if "code_chunks" not in inspector.get_table_names():
        return
    if "code_chunks_fts" not in inspector.get_table_names():
        init_fts_index(conn, rebuild=rebuild)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

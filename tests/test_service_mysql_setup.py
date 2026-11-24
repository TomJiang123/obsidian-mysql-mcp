from obsidian_mysql_mcp.repository import MySQLRepository
from obsidian_mysql_mcp.service import KnowledgeService


class SpyRepository(MySQLRepository):
    def __init__(self):
        super().__init__(user="test", password="test", database="test")
        self.calls = []

    def ensure_database(self):
        self.calls.append("database")

    def ensure_schema(self):
        self.calls.append("schema")


def test_schema_is_initialized_once_per_service(tmp_path):
    repository = SpyRepository()
    service = KnowledgeService(repository, str(tmp_path))
    service._ensure_mysql()
    service._ensure_mysql()
    assert repository.calls == ["database", "schema"]

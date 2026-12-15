"""Estado local compartilhado pelas rotas assistidas."""

from db.database import Database

db: Database | None = None
api_token: str = ""

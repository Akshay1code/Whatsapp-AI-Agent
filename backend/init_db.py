"""Initialize the configured local database without starting workers."""
from config.database import check_database_connection, create_indexes, database
from services.automation import DEFAULTS, sweep

if __name__ == "__main__":
    check_database_connection()
    create_indexes()
    database.settings.update_one({"_id": "global"}, {"$setOnInsert": DEFAULTS}, upsert=True)
    sweep()
    print("Indexes and simulation settings ready.")

# init_db.py

from aio_reader.database import engine, Base
import aio_reader.models  # Required to register tables on metadata

def init_database():
    print("Generating SQLite database layout...")
    Base.metadata.create_all(bind=engine)
    print("Tables generated successfully!")

if __name__ == "__main__":
    init_database()
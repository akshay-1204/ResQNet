from app.database.database import engine

try:
    with engine.connect() as connection:
        result = connection.exec_driver_sql(
            "SELECT current_database();"
        )

        database_name = result.scalar()

        print("Database connection successful!")
        print("Connected database:", database_name)

except Exception as error:
    print("Database connection failed!")
    print("Error:", error)

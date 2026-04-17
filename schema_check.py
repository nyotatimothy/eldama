import pyodbc

conn = pyodbc.connect(
    "DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=ogilvy-eng-bot-sqlserver.database.windows.net;"
    "DATABASE=ogilvy-eng-bot-db;"
    "UID=ogilvyadmin;"
    "PWD=OgilvyB0tAt2026;"
    "Encrypt=yes;"
    "TrustServerCertificate=no;"
    "Connection Timeout=30;"
)
cursor = conn.cursor()

cursor.execute("""
    SELECT TABLE_NAME
    FROM INFORMATION_SCHEMA.TABLES
    WHERE TABLE_TYPE='BASE TABLE'
    ORDER BY TABLE_NAME
""")
tables = [r[0] for r in cursor.fetchall()]
print("=== TABLES ===")
for t in tables:
    print(" ", t)

print("\n=== COLUMN STRUCTURES ===")
for t in tables:
    cursor.execute("""
        SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH,
               IS_NULLABLE, COLUMN_DEFAULT
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_NAME = ?
        ORDER BY ORDINAL_POSITION
    """, t)
    print(f"\n[{t}]")
    for row in cursor.fetchall():
        col, dtype, maxlen, nullable, default = row
        detail = dtype
        if maxlen:
            detail += f"({maxlen})"
        detail += " NULL" if nullable == "YES" else " NOT NULL"
        if default:
            detail += f" DEFAULT {default}"
        print(f"  {col}: {detail}")

print("\n=== FOREIGN KEYS ===")
cursor.execute("""
    SELECT
        fk.name AS fk_name,
        tp.name AS parent_table,
        cp.name AS parent_col,
        tr.name AS ref_table,
        cr.name AS ref_col
    FROM sys.foreign_keys fk
    JOIN sys.foreign_key_columns fkc ON fk.object_id = fkc.constraint_object_id
    JOIN sys.tables tp ON tp.object_id = fk.parent_object_id
    JOIN sys.columns cp ON cp.object_id = tp.object_id AND cp.column_id = fkc.parent_column_id
    JOIN sys.tables tr ON tr.object_id = fk.referenced_object_id
    JOIN sys.columns cr ON cr.object_id = tr.object_id AND cr.column_id = fkc.referenced_column_id
    ORDER BY tp.name, fk.name
""")
for row in cursor.fetchall():
    print(f"  {row[1]}.{row[2]} -> {row[3]}.{row[4]}  ({row[0]})")

conn.close()

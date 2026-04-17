-- Adds a lightweight index for common document keyword lookups.
-- This keeps v1 keyword search on title/category/date performant.

IF NOT EXISTS (
    SELECT 1
    FROM sys.indexes
    WHERE name = 'IX_documents_title_category_date'
      AND object_id = OBJECT_ID('documents')
)
BEGIN
    CREATE INDEX IX_documents_title_category_date
    ON documents (title, category, date_added DESC);
END;

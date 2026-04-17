/*
  009_project_priority_due_date_and_history.sql
  Adds project priority, due date, and lightweight change history for timeline movement.
*/

IF COL_LENGTH('dbo.projects', 'priority_rank') IS NULL
BEGIN
    ALTER TABLE dbo.projects
    ADD priority_rank INT NULL;
END;
GO

IF COL_LENGTH('dbo.projects', 'due_date') IS NULL
BEGIN
    ALTER TABLE dbo.projects
    ADD due_date DATE NULL;
END;
GO

IF OBJECT_ID('dbo.project_change_log', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.project_change_log (
        id INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_project_change_log PRIMARY KEY,
        project_id INT NOT NULL,
        field_name NVARCHAR(100) NOT NULL,
        old_value NVARCHAR(4000) NULL,
        new_value NVARCHAR(4000) NULL,
        changed_at DATETIME2(0) NOT NULL CONSTRAINT DF_project_change_log_changed_at DEFAULT SYSUTCDATETIME(),
        changed_by_engineer_id INT NULL
    );
END;
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.foreign_keys WHERE name = 'FK_project_change_log_project'
)
BEGIN
    ALTER TABLE dbo.project_change_log
        ADD CONSTRAINT FK_project_change_log_project
            FOREIGN KEY (project_id) REFERENCES dbo.projects(id);
END;
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.foreign_keys WHERE name = 'FK_project_change_log_engineer'
)
BEGIN
    ALTER TABLE dbo.project_change_log
        ADD CONSTRAINT FK_project_change_log_engineer
            FOREIGN KEY (changed_by_engineer_id) REFERENCES dbo.engineers(id);
END;
GO

CREATE OR ALTER TRIGGER dbo.trg_projects_change_log
ON dbo.projects
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;

    INSERT INTO dbo.project_change_log (project_id, field_name, old_value, new_value)
    SELECT i.id, v.field_name, v.old_value, v.new_value
    FROM inserted i
    JOIN deleted d ON d.id = i.id
    CROSS APPLY (
        VALUES
            ('status', CONVERT(NVARCHAR(4000), d.status), CONVERT(NVARCHAR(4000), i.status)),
            ('stage', CONVERT(NVARCHAR(4000), d.stage), CONVERT(NVARCHAR(4000), i.stage)),
            ('priority_rank', CONVERT(NVARCHAR(4000), d.priority_rank), CONVERT(NVARCHAR(4000), i.priority_rank)),
            ('due_date', CONVERT(NVARCHAR(4000), d.due_date, 23), CONVERT(NVARCHAR(4000), i.due_date, 23))
    ) v(field_name, old_value, new_value)
    WHERE ISNULL(v.old_value, '') <> ISNULL(v.new_value, '');
END;
GO

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;

/*
  Enrich github_project_items with additional issue metadata.
*/

BEGIN TRY
    BEGIN TRANSACTION;

    IF COL_LENGTH('dbo.github_project_items', 'milestone') IS NULL
        ALTER TABLE dbo.github_project_items ADD milestone NVARCHAR(255) NULL;

    IF COL_LENGTH('dbo.github_project_items', 'comments_count') IS NULL
        ALTER TABLE dbo.github_project_items ADD comments_count INT NOT NULL CONSTRAINT DF_github_project_items_comments_count DEFAULT 0;

    IF COL_LENGTH('dbo.github_project_items', 'closed_at') IS NULL
        ALTER TABLE dbo.github_project_items ADD closed_at DATETIME2(0) NULL;

    IF COL_LENGTH('dbo.github_project_items', 'pr_linked') IS NULL
        ALTER TABLE dbo.github_project_items ADD pr_linked BIT NOT NULL CONSTRAINT DF_github_project_items_pr_linked DEFAULT 0;

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_github_project_items_milestone' AND object_id = OBJECT_ID('dbo.github_project_items')
    )
        CREATE INDEX IX_github_project_items_milestone ON dbo.github_project_items(milestone);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_github_project_items_closed_at' AND object_id = OBJECT_ID('dbo.github_project_items')
    )
        CREATE INDEX IX_github_project_items_closed_at ON dbo.github_project_items(closed_at);

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0
        ROLLBACK TRANSACTION;
    THROW;
END CATCH;
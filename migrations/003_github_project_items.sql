SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;

/*
  GitHub Project board items schema.
  Persists items from GitHub Projects (v2) for reporting and filtering.
*/

BEGIN TRY
    BEGIN TRANSACTION;

    IF OBJECT_ID('dbo.github_project_items', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.github_project_items (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            github_project_number INT NOT NULL,
            github_project_item_id NVARCHAR(100) NOT NULL,
            repo_id INT NULL,
            repo_owner NVARCHAR(255) NULL,
            repo_name NVARCHAR(255) NULL,
            linked_project_id INT NULL,
            content_type NVARCHAR(50) NOT NULL,
            github_issue_number INT NULL,
            github_node_id NVARCHAR(100) NULL,
            title NVARCHAR(500) NULL,
            body NVARCHAR(MAX) NULL,
            state NVARCHAR(50) NULL,
            status NVARCHAR(255) NULL,
            labels NVARCHAR(MAX) NULL,
            assignee NVARCHAR(255) NULL,
            html_url NVARCHAR(2048) NULL,
            created_at DATETIME2(0) NULL,
            updated_at DATETIME2(0) NULL,
            synced_at DATETIME2(0) NOT NULL CONSTRAINT DF_github_project_items_synced_at DEFAULT SYSUTCDATETIME()
        );
    END;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_github_project_items_repo'
    )
        ALTER TABLE dbo.github_project_items
            ADD CONSTRAINT FK_github_project_items_repo
                FOREIGN KEY (repo_id) REFERENCES dbo.github_repos(id);

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_github_project_items_project'
    )
        ALTER TABLE dbo.github_project_items
            ADD CONSTRAINT FK_github_project_items_project
                FOREIGN KEY (linked_project_id) REFERENCES dbo.projects(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'UX_github_project_items_project_item' AND object_id = OBJECT_ID('dbo.github_project_items')
    )
        CREATE UNIQUE INDEX UX_github_project_items_project_item
            ON dbo.github_project_items(github_project_number, github_project_item_id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_github_project_items_repo_id' AND object_id = OBJECT_ID('dbo.github_project_items')
    )
        CREATE INDEX IX_github_project_items_repo_id ON dbo.github_project_items(repo_id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_github_project_items_status' AND object_id = OBJECT_ID('dbo.github_project_items')
    )
        CREATE INDEX IX_github_project_items_status ON dbo.github_project_items(status);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_github_project_items_synced_at' AND object_id = OBJECT_ID('dbo.github_project_items')
    )
        CREATE INDEX IX_github_project_items_synced_at ON dbo.github_project_items(synced_at);

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0
        ROLLBACK TRANSACTION;
    THROW;
END CATCH;
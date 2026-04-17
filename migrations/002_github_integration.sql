SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;

/*
  GitHub integration schema.
  Adds repository linkage and synced issue storage for project-level reporting.
*/

BEGIN TRY
    BEGIN TRANSACTION;

    IF OBJECT_ID('dbo.github_repos', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.github_repos (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            repo_owner NVARCHAR(255) NOT NULL,
            repo_name NVARCHAR(255) NOT NULL,
            linked_project_id INT NULL,
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_github_repos_created_at DEFAULT SYSUTCDATETIME()
        );
    END;

    IF COL_LENGTH('dbo.github_repos', 'repo_owner') IS NULL
        ALTER TABLE dbo.github_repos ADD repo_owner NVARCHAR(255) NOT NULL CONSTRAINT DF_github_repos_owner DEFAULT '';

    IF COL_LENGTH('dbo.github_repos', 'repo_name') IS NULL
        ALTER TABLE dbo.github_repos ADD repo_name NVARCHAR(255) NOT NULL CONSTRAINT DF_github_repos_name DEFAULT '';

    IF COL_LENGTH('dbo.github_repos', 'linked_project_id') IS NULL
        ALTER TABLE dbo.github_repos ADD linked_project_id INT NULL;

    IF COL_LENGTH('dbo.github_repos', 'created_at') IS NULL
    BEGIN
        ALTER TABLE dbo.github_repos
            ADD created_at DATETIME2(0) NOT NULL
                CONSTRAINT DF_github_repos_created_at_2 DEFAULT SYSUTCDATETIME();
    END;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_github_repos_project'
    )
        ALTER TABLE dbo.github_repos
            ADD CONSTRAINT FK_github_repos_project
                FOREIGN KEY (linked_project_id) REFERENCES dbo.projects(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'UX_github_repos_owner_name' AND object_id = OBJECT_ID('dbo.github_repos')
    )
        CREATE UNIQUE INDEX UX_github_repos_owner_name ON dbo.github_repos(repo_owner, repo_name);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_github_repos_linked_project_id' AND object_id = OBJECT_ID('dbo.github_repos')
    )
        CREATE INDEX IX_github_repos_linked_project_id ON dbo.github_repos(linked_project_id);

    IF OBJECT_ID('dbo.github_issues', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.github_issues (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            repo_id INT NOT NULL,
            github_issue_number INT NOT NULL,
            title NVARCHAR(500) NOT NULL,
            body NVARCHAR(MAX) NULL,
            state NVARCHAR(50) NOT NULL,
            labels NVARCHAR(MAX) NULL,
            assignee NVARCHAR(255) NULL,
            html_url NVARCHAR(2048) NOT NULL,
            created_at DATETIME2(0) NOT NULL,
            updated_at DATETIME2(0) NOT NULL,
            synced_at DATETIME2(0) NOT NULL CONSTRAINT DF_github_issues_synced_at DEFAULT SYSUTCDATETIME()
        );
    END;

    IF COL_LENGTH('dbo.github_issues', 'repo_id') IS NULL
        ALTER TABLE dbo.github_issues ADD repo_id INT NOT NULL CONSTRAINT DF_github_issues_repo_id DEFAULT 0;

    IF COL_LENGTH('dbo.github_issues', 'github_issue_number') IS NULL
        ALTER TABLE dbo.github_issues ADD github_issue_number INT NOT NULL CONSTRAINT DF_github_issues_number DEFAULT 0;

    IF COL_LENGTH('dbo.github_issues', 'title') IS NULL
        ALTER TABLE dbo.github_issues ADD title NVARCHAR(500) NOT NULL CONSTRAINT DF_github_issues_title DEFAULT '';

    IF COL_LENGTH('dbo.github_issues', 'body') IS NULL
        ALTER TABLE dbo.github_issues ADD body NVARCHAR(MAX) NULL;

    IF COL_LENGTH('dbo.github_issues', 'state') IS NULL
        ALTER TABLE dbo.github_issues ADD state NVARCHAR(50) NOT NULL CONSTRAINT DF_github_issues_state DEFAULT 'open';

    IF COL_LENGTH('dbo.github_issues', 'labels') IS NULL
        ALTER TABLE dbo.github_issues ADD labels NVARCHAR(MAX) NULL;

    IF COL_LENGTH('dbo.github_issues', 'assignee') IS NULL
        ALTER TABLE dbo.github_issues ADD assignee NVARCHAR(255) NULL;

    IF COL_LENGTH('dbo.github_issues', 'html_url') IS NULL
        ALTER TABLE dbo.github_issues ADD html_url NVARCHAR(2048) NOT NULL CONSTRAINT DF_github_issues_url DEFAULT '';

    IF COL_LENGTH('dbo.github_issues', 'created_at') IS NULL
        ALTER TABLE dbo.github_issues ADD created_at DATETIME2(0) NOT NULL CONSTRAINT DF_github_issues_created_at DEFAULT SYSUTCDATETIME();

    IF COL_LENGTH('dbo.github_issues', 'updated_at') IS NULL
        ALTER TABLE dbo.github_issues ADD updated_at DATETIME2(0) NOT NULL CONSTRAINT DF_github_issues_updated_at DEFAULT SYSUTCDATETIME();

    IF COL_LENGTH('dbo.github_issues', 'synced_at') IS NULL
        ALTER TABLE dbo.github_issues ADD synced_at DATETIME2(0) NOT NULL CONSTRAINT DF_github_issues_synced_at_2 DEFAULT SYSUTCDATETIME();

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_github_issues_repo'
    )
        ALTER TABLE dbo.github_issues
            ADD CONSTRAINT FK_github_issues_repo
                FOREIGN KEY (repo_id) REFERENCES dbo.github_repos(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'UX_github_issues_repo_number' AND object_id = OBJECT_ID('dbo.github_issues')
    )
        CREATE UNIQUE INDEX UX_github_issues_repo_number ON dbo.github_issues(repo_id, github_issue_number);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_github_issues_state' AND object_id = OBJECT_ID('dbo.github_issues')
    )
        CREATE INDEX IX_github_issues_state ON dbo.github_issues(state);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_github_issues_updated_at' AND object_id = OBJECT_ID('dbo.github_issues')
    )
        CREATE INDEX IX_github_issues_updated_at ON dbo.github_issues(updated_at);

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0
        ROLLBACK TRANSACTION;
    THROW;
END CATCH;
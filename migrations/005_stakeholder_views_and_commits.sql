SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;

/*
  Stakeholder dynamic views and commit activity foundation.
*/

BEGIN TRY
    BEGIN TRANSACTION;

    /* =========================
       Stakeholder auth fields
       ========================= */
    IF COL_LENGTH('dbo.stakeholders', 'login_username') IS NULL
        ALTER TABLE dbo.stakeholders ADD login_username NVARCHAR(120) NULL;

    IF COL_LENGTH('dbo.stakeholders', 'phone_number') IS NULL
        ALTER TABLE dbo.stakeholders ADD phone_number NVARCHAR(50) NULL;

    IF COL_LENGTH('dbo.stakeholders', 'password_hash') IS NULL
        ALTER TABLE dbo.stakeholders ADD password_hash NVARCHAR(255) NULL;

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'UX_stakeholders_login_username' AND object_id = OBJECT_ID('dbo.stakeholders')
    )
        EXEC('CREATE UNIQUE INDEX UX_stakeholders_login_username
            ON dbo.stakeholders(login_username)
            WHERE login_username IS NOT NULL');

    /* =========================
       Stakeholder dashboard views
       ========================= */
    IF OBJECT_ID('dbo.stakeholder_dashboard_views', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.stakeholder_dashboard_views (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            name NVARCHAR(255) NOT NULL,
            description NVARCHAR(MAX) NULL,
            is_active BIT NOT NULL CONSTRAINT DF_stakeholder_dashboard_views_is_active DEFAULT 1,
            created_by_engineer_id INT NULL,
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_stakeholder_dashboard_views_created_at DEFAULT SYSUTCDATETIME(),
            updated_at DATETIME2(0) NULL
        );
    END;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_stakeholder_dashboard_views_created_by'
    )
        ALTER TABLE dbo.stakeholder_dashboard_views
            ADD CONSTRAINT FK_stakeholder_dashboard_views_created_by
                FOREIGN KEY (created_by_engineer_id) REFERENCES dbo.engineers(id);

    IF OBJECT_ID('dbo.stakeholder_dashboard_view_rules', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.stakeholder_dashboard_view_rules (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            view_id INT NOT NULL,
            rule_key NVARCHAR(100) NOT NULL,
            rule_value NVARCHAR(500) NOT NULL,
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_stakeholder_dashboard_view_rules_created_at DEFAULT SYSUTCDATETIME()
        );
    END;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_stakeholder_dashboard_view_rules_view'
    )
        ALTER TABLE dbo.stakeholder_dashboard_view_rules
            ADD CONSTRAINT FK_stakeholder_dashboard_view_rules_view
                FOREIGN KEY (view_id) REFERENCES dbo.stakeholder_dashboard_views(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_stakeholder_dashboard_view_rules_view_id' AND object_id = OBJECT_ID('dbo.stakeholder_dashboard_view_rules')
    )
        CREATE INDEX IX_stakeholder_dashboard_view_rules_view_id
            ON dbo.stakeholder_dashboard_view_rules(view_id);

    IF OBJECT_ID('dbo.stakeholder_dashboard_assignments', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.stakeholder_dashboard_assignments (
            stakeholder_id INT NOT NULL,
            view_id INT NOT NULL,
            assigned_by_engineer_id INT NULL,
            assigned_at DATETIME2(0) NOT NULL CONSTRAINT DF_stakeholder_dashboard_assignments_assigned_at DEFAULT SYSUTCDATETIME(),
            CONSTRAINT PK_stakeholder_dashboard_assignments PRIMARY KEY (stakeholder_id)
        );
    END;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_stakeholder_dashboard_assignments_stakeholder'
    )
        ALTER TABLE dbo.stakeholder_dashboard_assignments
            ADD CONSTRAINT FK_stakeholder_dashboard_assignments_stakeholder
                FOREIGN KEY (stakeholder_id) REFERENCES dbo.stakeholders(id);

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_stakeholder_dashboard_assignments_view'
    )
        ALTER TABLE dbo.stakeholder_dashboard_assignments
            ADD CONSTRAINT FK_stakeholder_dashboard_assignments_view
                FOREIGN KEY (view_id) REFERENCES dbo.stakeholder_dashboard_views(id);

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_stakeholder_dashboard_assignments_assigned_by'
    )
        ALTER TABLE dbo.stakeholder_dashboard_assignments
            ADD CONSTRAINT FK_stakeholder_dashboard_assignments_assigned_by
                FOREIGN KEY (assigned_by_engineer_id) REFERENCES dbo.engineers(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_stakeholder_dashboard_assignments_view_id' AND object_id = OBJECT_ID('dbo.stakeholder_dashboard_assignments')
    )
        CREATE INDEX IX_stakeholder_dashboard_assignments_view_id
            ON dbo.stakeholder_dashboard_assignments(view_id);

    /* =========================
       Engineer GitHub identity
       ========================= */
    IF COL_LENGTH('dbo.engineers', 'github_username') IS NULL
        ALTER TABLE dbo.engineers ADD github_username NVARCHAR(120) NULL;

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'UX_engineers_github_username' AND object_id = OBJECT_ID('dbo.engineers')
    )
        EXEC('CREATE UNIQUE INDEX UX_engineers_github_username
            ON dbo.engineers(github_username)
            WHERE github_username IS NOT NULL');

    /* =========================
       GitHub commits
       ========================= */
    IF OBJECT_ID('dbo.github_commits', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.github_commits (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            repo_id INT NOT NULL,
            repo_owner NVARCHAR(255) NOT NULL,
            repo_name NVARCHAR(255) NOT NULL,
            sha NVARCHAR(64) NOT NULL,
            message NVARCHAR(MAX) NULL,
            author_name NVARCHAR(255) NULL,
            author_email NVARCHAR(320) NULL,
            authored_at DATETIME2(0) NULL,
            committed_at DATETIME2(0) NULL,
            html_url NVARCHAR(2048) NULL,
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_github_commits_created_at DEFAULT SYSUTCDATETIME(),
            synced_at DATETIME2(0) NOT NULL CONSTRAINT DF_github_commits_synced_at DEFAULT SYSUTCDATETIME()
        );
    END;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_github_commits_repo'
    )
        ALTER TABLE dbo.github_commits
            ADD CONSTRAINT FK_github_commits_repo
                FOREIGN KEY (repo_id) REFERENCES dbo.github_repos(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'UX_github_commits_repo_sha' AND object_id = OBJECT_ID('dbo.github_commits')
    )
        CREATE UNIQUE INDEX UX_github_commits_repo_sha
            ON dbo.github_commits(repo_id, sha);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_github_commits_committed_at' AND object_id = OBJECT_ID('dbo.github_commits')
    )
        CREATE INDEX IX_github_commits_committed_at
            ON dbo.github_commits(committed_at DESC);

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0
        ROLLBACK TRANSACTION;
    THROW;
END CATCH;

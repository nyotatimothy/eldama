SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;

/*
  AI Project Management schema migration.
  Compatible with existing tables in this repository.
*/

BEGIN TRY
    BEGIN TRANSACTION;

    /* =========================
       Clients
       ========================= */
    IF OBJECT_ID('dbo.clients', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.clients (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            name NVARCHAR(255) NOT NULL,
            industry NVARCHAR(255) NULL,
            contact_person NVARCHAR(255) NULL,
            contact_email NVARCHAR(320) NULL,
            department_id INT NULL,
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_clients_created_at DEFAULT SYSUTCDATETIME(),
            updated_at DATETIME2(0) NULL
        );
    END;

    IF COL_LENGTH('dbo.clients', 'industry') IS NULL
        ALTER TABLE dbo.clients ADD industry NVARCHAR(255) NULL;

    IF COL_LENGTH('dbo.clients', 'contact_person') IS NULL
        ALTER TABLE dbo.clients ADD contact_person NVARCHAR(255) NULL;

    IF COL_LENGTH('dbo.clients', 'contact_email') IS NULL
        ALTER TABLE dbo.clients ADD contact_email NVARCHAR(320) NULL;

    IF COL_LENGTH('dbo.clients', 'created_at') IS NULL
    BEGIN
        ALTER TABLE dbo.clients
            ADD created_at DATETIME2(0) NOT NULL
                CONSTRAINT DF_clients_created_at_2 DEFAULT SYSUTCDATETIME();
    END;

    IF COL_LENGTH('dbo.clients', 'updated_at') IS NULL
        ALTER TABLE dbo.clients ADD updated_at DATETIME2(0) NULL;

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_clients_name' AND object_id = OBJECT_ID('dbo.clients')
    )
        CREATE INDEX IX_clients_name ON dbo.clients(name);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_clients_contact_email' AND object_id = OBJECT_ID('dbo.clients')
    )
        CREATE INDEX IX_clients_contact_email ON dbo.clients(contact_email);

    /* Optional alias mapping for natural-language resolution. */
    IF OBJECT_ID('dbo.client_aliases', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.client_aliases (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            client_id INT NOT NULL,
            alias NVARCHAR(255) NOT NULL,
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_client_aliases_created_at DEFAULT SYSUTCDATETIME()
        );
    END;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_client_aliases_client'
    )
        ALTER TABLE dbo.client_aliases
            ADD CONSTRAINT FK_client_aliases_client
                FOREIGN KEY (client_id) REFERENCES dbo.clients(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'UX_client_aliases_client_alias' AND object_id = OBJECT_ID('dbo.client_aliases')
    )
        CREATE UNIQUE INDEX UX_client_aliases_client_alias ON dbo.client_aliases(client_id, alias);

    /* =========================
       Engineers
       ========================= */
    IF OBJECT_ID('dbo.engineers', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.engineers (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            name NVARCHAR(255) NOT NULL,
            email NVARCHAR(320) NOT NULL,
            role NVARCHAR(100) NULL,
            phone_number NVARCHAR(50) NULL,
            teams_id NVARCHAR(255) NULL,
            department_id INT NULL,
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_engineers_created_at DEFAULT SYSUTCDATETIME()
        );
    END;

    IF COL_LENGTH('dbo.engineers', 'phone_number') IS NULL
        ALTER TABLE dbo.engineers ADD phone_number NVARCHAR(50) NULL;

    IF COL_LENGTH('dbo.engineers', 'created_at') IS NULL
    BEGIN
        ALTER TABLE dbo.engineers
            ADD created_at DATETIME2(0) NOT NULL
                CONSTRAINT DF_engineers_created_at_2 DEFAULT SYSUTCDATETIME();
    END;

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'UX_engineers_email' AND object_id = OBJECT_ID('dbo.engineers')
    )
        CREATE UNIQUE INDEX UX_engineers_email ON dbo.engineers(email);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_engineers_name' AND object_id = OBJECT_ID('dbo.engineers')
    )
        CREATE INDEX IX_engineers_name ON dbo.engineers(name);

    /* =========================
       Projects
       ========================= */
    IF OBJECT_ID('dbo.projects', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.projects (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            name NVARCHAR(255) NOT NULL,
            workstream NVARCHAR(255) NULL,
            client_id INT NOT NULL,
            type NVARCHAR(100) NULL,
            stage NVARCHAR(255) NULL,
            business_owner NVARCHAR(255) NULL,
            engineering_lead_id INT NULL,
            engineering_lead_raw NVARCHAR(255) NULL,
            commercial_status NVARCHAR(255) NULL,
            risks NVARCHAR(MAX) NULL,
            your_role NVARCHAR(255) NULL,
            brief_context NVARCHAR(MAX) NULL,
            repo_links NVARCHAR(MAX) NULL,
            staging_link NVARCHAR(2048) NULL,
            prod_link NVARCHAR(2048) NULL,
            status NVARCHAR(50) NOT NULL CONSTRAINT DF_projects_status DEFAULT 'active',
            department_id INT NULL,
            current_state NVARCHAR(MAX) NULL,
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_projects_created_at DEFAULT SYSUTCDATETIME(),
            updated_at DATETIME2(0) NULL
        );
    END;

    IF COL_LENGTH('dbo.projects', 'workstream') IS NULL
        ALTER TABLE dbo.projects ADD workstream NVARCHAR(255) NULL;

    IF COL_LENGTH('dbo.projects', 'stage') IS NULL
        ALTER TABLE dbo.projects ADD stage NVARCHAR(255) NULL;

    IF COL_LENGTH('dbo.projects', 'type') IS NULL
        ALTER TABLE dbo.projects ADD type NVARCHAR(100) NULL;

    IF COL_LENGTH('dbo.projects', 'business_owner') IS NULL
        ALTER TABLE dbo.projects ADD business_owner NVARCHAR(255) NULL;

    IF COL_LENGTH('dbo.projects', 'engineering_lead_id') IS NULL
        ALTER TABLE dbo.projects ADD engineering_lead_id INT NULL;

    IF COL_LENGTH('dbo.projects', 'engineering_lead_raw') IS NULL
        ALTER TABLE dbo.projects ADD engineering_lead_raw NVARCHAR(255) NULL;

    IF COL_LENGTH('dbo.projects', 'commercial_status') IS NULL
        ALTER TABLE dbo.projects ADD commercial_status NVARCHAR(255) NULL;

    IF COL_LENGTH('dbo.projects', 'risks') IS NULL
        ALTER TABLE dbo.projects ADD risks NVARCHAR(MAX) NULL;

    IF COL_LENGTH('dbo.projects', 'your_role') IS NULL
        ALTER TABLE dbo.projects ADD your_role NVARCHAR(255) NULL;

    IF COL_LENGTH('dbo.projects', 'brief_context') IS NULL
        ALTER TABLE dbo.projects ADD brief_context NVARCHAR(MAX) NULL;

    IF COL_LENGTH('dbo.projects', 'repo_links') IS NULL
        ALTER TABLE dbo.projects ADD repo_links NVARCHAR(MAX) NULL;

    IF COL_LENGTH('dbo.projects', 'staging_link') IS NULL
        ALTER TABLE dbo.projects ADD staging_link NVARCHAR(2048) NULL;

    IF COL_LENGTH('dbo.projects', 'prod_link') IS NULL
        ALTER TABLE dbo.projects ADD prod_link NVARCHAR(2048) NULL;

    IF COL_LENGTH('dbo.projects', 'created_at') IS NULL
    BEGIN
        ALTER TABLE dbo.projects
            ADD created_at DATETIME2(0) NOT NULL
                CONSTRAINT DF_projects_created_at_2 DEFAULT SYSUTCDATETIME();
    END;

    IF COL_LENGTH('dbo.projects', 'updated_at') IS NULL
        ALTER TABLE dbo.projects ADD updated_at DATETIME2(0) NULL;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_projects_client'
    )
        ALTER TABLE dbo.projects
            ADD CONSTRAINT FK_projects_client
                FOREIGN KEY (client_id) REFERENCES dbo.clients(id);

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_projects_engineering_lead'
    )
        ALTER TABLE dbo.projects
            ADD CONSTRAINT FK_projects_engineering_lead
                FOREIGN KEY (engineering_lead_id) REFERENCES dbo.engineers(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_projects_name' AND object_id = OBJECT_ID('dbo.projects')
    )
        CREATE INDEX IX_projects_name ON dbo.projects(name);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_projects_client_id' AND object_id = OBJECT_ID('dbo.projects')
    )
        CREATE INDEX IX_projects_client_id ON dbo.projects(client_id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_projects_stage_status' AND object_id = OBJECT_ID('dbo.projects')
    )
        CREATE INDEX IX_projects_stage_status ON dbo.projects(stage, status);

    /* Optional alias mapping for natural-language resolution. */
    IF OBJECT_ID('dbo.project_aliases', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.project_aliases (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            project_id INT NOT NULL,
            alias NVARCHAR(255) NOT NULL,
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_project_aliases_created_at DEFAULT SYSUTCDATETIME()
        );
    END;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_project_aliases_project'
    )
        ALTER TABLE dbo.project_aliases
            ADD CONSTRAINT FK_project_aliases_project
                FOREIGN KEY (project_id) REFERENCES dbo.projects(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'UX_project_aliases_project_alias' AND object_id = OBJECT_ID('dbo.project_aliases')
    )
        CREATE UNIQUE INDEX UX_project_aliases_project_alias ON dbo.project_aliases(project_id, alias);

    /* =========================
       Project <-> Engineer (Many-to-Many)
       ========================= */
    IF OBJECT_ID('dbo.engineer_projects', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.engineer_projects (
            engineer_id INT NOT NULL,
            project_id INT NOT NULL,
            assigned_at DATETIME2(0) NOT NULL CONSTRAINT DF_engineer_projects_assigned_at DEFAULT SYSUTCDATETIME(),
            CONSTRAINT PK_engineer_projects PRIMARY KEY (engineer_id, project_id)
        );
    END;

    IF COL_LENGTH('dbo.engineer_projects', 'assigned_at') IS NULL
    BEGIN
        ALTER TABLE dbo.engineer_projects
            ADD assigned_at DATETIME2(0) NOT NULL
                CONSTRAINT DF_engineer_projects_assigned_at_2 DEFAULT SYSUTCDATETIME();
    END;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_engineer_projects_engineer'
    )
        ALTER TABLE dbo.engineer_projects
            ADD CONSTRAINT FK_engineer_projects_engineer
                FOREIGN KEY (engineer_id) REFERENCES dbo.engineers(id);

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_engineer_projects_project'
    )
        ALTER TABLE dbo.engineer_projects
            ADD CONSTRAINT FK_engineer_projects_project
                FOREIGN KEY (project_id) REFERENCES dbo.projects(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_engineer_projects_project_id' AND object_id = OBJECT_ID('dbo.engineer_projects')
    )
        CREATE INDEX IX_engineer_projects_project_id ON dbo.engineer_projects(project_id);

    /* =========================
       Project Updates (Daily Logs)
       ========================= */
    IF OBJECT_ID('dbo.project_updates', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.project_updates (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            engineer_id INT NOT NULL,
            project_id INT NOT NULL,
            client_id INT NULL,
            update_date DATE NOT NULL,
            update_text NVARCHAR(MAX) NOT NULL,
            raw_input NVARCHAR(MAX) NULL,
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_project_updates_created_at DEFAULT SYSUTCDATETIME()
        );
    END;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_project_updates_engineer'
    )
        ALTER TABLE dbo.project_updates
            ADD CONSTRAINT FK_project_updates_engineer
                FOREIGN KEY (engineer_id) REFERENCES dbo.engineers(id);

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_project_updates_project'
    )
        ALTER TABLE dbo.project_updates
            ADD CONSTRAINT FK_project_updates_project
                FOREIGN KEY (project_id) REFERENCES dbo.projects(id);

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_project_updates_client'
    )
        ALTER TABLE dbo.project_updates
            ADD CONSTRAINT FK_project_updates_client
                FOREIGN KEY (client_id) REFERENCES dbo.clients(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_project_updates_project_date' AND object_id = OBJECT_ID('dbo.project_updates')
    )
        CREATE INDEX IX_project_updates_project_date ON dbo.project_updates(project_id, update_date DESC);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_project_updates_engineer_date' AND object_id = OBJECT_ID('dbo.project_updates')
    )
        CREATE INDEX IX_project_updates_engineer_date ON dbo.project_updates(engineer_id, update_date DESC);

    /* =========================
       Compliance / Security Forms
       ========================= */
    IF OBJECT_ID('dbo.compliance_forms', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.compliance_forms (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            form_name NVARCHAR(255) NOT NULL,
            assigned_to_engineer_id INT NOT NULL,
            due_date DATE NOT NULL,
            submitted_date DATE NULL,
            status NVARCHAR(20) NOT NULL,
            project_id INT NULL,
            notes NVARCHAR(MAX) NULL,
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_compliance_forms_created_at DEFAULT SYSUTCDATETIME(),
            CONSTRAINT CK_compliance_forms_status CHECK (status IN ('Pending', 'Submitted', 'Overdue'))
        );
    END;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_compliance_forms_engineer'
    )
        ALTER TABLE dbo.compliance_forms
            ADD CONSTRAINT FK_compliance_forms_engineer
                FOREIGN KEY (assigned_to_engineer_id) REFERENCES dbo.engineers(id);

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_compliance_forms_project'
    )
        ALTER TABLE dbo.compliance_forms
            ADD CONSTRAINT FK_compliance_forms_project
                FOREIGN KEY (project_id) REFERENCES dbo.projects(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_compliance_forms_status_due_date' AND object_id = OBJECT_ID('dbo.compliance_forms')
    )
        CREATE INDEX IX_compliance_forms_status_due_date ON dbo.compliance_forms(status, due_date);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_compliance_forms_assigned_to' AND object_id = OBJECT_ID('dbo.compliance_forms')
    )
        CREATE INDEX IX_compliance_forms_assigned_to ON dbo.compliance_forms(assigned_to_engineer_id);

    /* =========================
       Documents / Guidelines
       ========================= */
    IF OBJECT_ID('dbo.documents', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.documents (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            title NVARCHAR(500) NOT NULL,
            content NVARCHAR(MAX) NOT NULL,
            date_added DATETIME2(0) NOT NULL CONSTRAINT DF_documents_date_added DEFAULT SYSUTCDATETIME(),
            category NVARCHAR(100) NULL,
            source NVARCHAR(50) NOT NULL CONSTRAINT DF_documents_source DEFAULT 'manual',
            uploaded_by NVARCHAR(255) NULL
        );
    END;

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_documents_category_date' AND object_id = OBJECT_ID('dbo.documents')
    )
        CREATE INDEX IX_documents_category_date ON dbo.documents(category, date_added DESC);

    /* =========================
       Emails (Manual Entry)
       ========================= */
    IF OBJECT_ID('dbo.emails', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.emails (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            sender NVARCHAR(320) NOT NULL,
            date_sent DATETIME2(0) NOT NULL,
            subject NVARCHAR(500) NULL,
            message_body NVARCHAR(MAX) NOT NULL,
            related_project_id INT NULL,
            related_client_id INT NULL,
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_emails_created_at DEFAULT SYSUTCDATETIME()
        );
    END;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_emails_related_project'
    )
        ALTER TABLE dbo.emails
            ADD CONSTRAINT FK_emails_related_project
                FOREIGN KEY (related_project_id) REFERENCES dbo.projects(id);

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_emails_related_client'
    )
        ALTER TABLE dbo.emails
            ADD CONSTRAINT FK_emails_related_client
                FOREIGN KEY (related_client_id) REFERENCES dbo.clients(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_emails_date_sent' AND object_id = OBJECT_ID('dbo.emails')
    )
        CREATE INDEX IX_emails_date_sent ON dbo.emails(date_sent DESC);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_emails_related_project' AND object_id = OBJECT_ID('dbo.emails')
    )
        CREATE INDEX IX_emails_related_project ON dbo.emails(related_project_id);

    /* =========================
       Reminder View (Proactive AI checks)
       ========================= */
    IF OBJECT_ID('dbo.vw_pending_or_overdue_forms', 'V') IS NOT NULL
        DROP VIEW dbo.vw_pending_or_overdue_forms;

    EXEC('CREATE VIEW dbo.vw_pending_or_overdue_forms AS
        SELECT
            cf.id AS form_id,
            cf.form_name,
            cf.status,
            cf.due_date,
            cf.submitted_date,
            e.name AS assigned_engineer,
            e.email AS assigned_engineer_email,
            p.name AS project_name,
            c.name AS client_name,
            CASE
                WHEN cf.status <> ''Submitted'' AND cf.due_date < CAST(SYSUTCDATETIME() AS DATE) THEN ''Overdue''
                WHEN cf.status <> ''Submitted'' AND cf.due_date = CAST(DATEADD(day, 1, SYSUTCDATETIME()) AS DATE) THEN ''Due Tomorrow''
                ELSE ''Pending''
            END AS reminder_bucket
        FROM dbo.compliance_forms cf
        JOIN dbo.engineers e ON e.id = cf.assigned_to_engineer_id
        LEFT JOIN dbo.projects p ON p.id = cf.project_id
        LEFT JOIN dbo.clients c ON c.id = p.client_id
        WHERE cf.status <> ''Submitted''
    ');

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0
        ROLLBACK TRANSACTION;

    DECLARE @ErrMsg NVARCHAR(4000) = ERROR_MESSAGE();
    DECLARE @ErrSeverity INT = ERROR_SEVERITY();
    DECLARE @ErrState INT = ERROR_STATE();

    RAISERROR(@ErrMsg, @ErrSeverity, @ErrState);
END CATCH;

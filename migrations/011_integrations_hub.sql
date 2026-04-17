SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;

/*
  011_integrations_hub.sql
  Creates the Integrations Hub schema for centralized external service credential management.
  
  Tables:
  - integrations: registry of all integration instances (GitHub, Wrike, AI Agents)
  - integration_secret_values: key/value secret storage with encryption support
  
  Strategy: separate secrets from non-secret config to minimize joins while keeping secrets segregated.
  Type-specific columns alongside config_json overflow for forward compatibility.
*/

BEGIN TRY
    BEGIN TRANSACTION;

    -- Create integrations table
    -- Registry for all integration instances (one row per configured integration)
    IF OBJECT_ID('dbo.integrations', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.integrations (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            integration_type NVARCHAR(50) NOT NULL,  -- 'github', 'wrike', 'ai_agent'
            display_name NVARCHAR(255) NOT NULL,
            status NVARCHAR(50) NOT NULL CONSTRAINT DF_integrations_status DEFAULT 'ready',  -- 'ready', 'error', 'testing', 'disabled'
            enabled BIT NOT NULL CONSTRAINT DF_integrations_enabled DEFAULT 1,
            
            -- GitHub-specific non-secret fields
            github_org NVARCHAR(255) NULL,
            github_project_number INT NULL,
            
            -- Wrike-specific non-secret fields
            wrike_folder_id NVARCHAR(255) NULL,
            wrike_webhook_url NVARCHAR(1024) NULL,
            
            -- AI Agent-specific non-secret fields
            ai_provider NVARCHAR(100) NULL,  -- 'openai', 'azure', 'custom', etc.
            ai_model NVARCHAR(255) NULL,
            ai_endpoint_url NVARCHAR(1024) NULL,
            ai_timeout_seconds INT NULL,
            ai_temperature FLOAT NULL,
            
            -- Generic metadata and overflow
            last_tested_at DATETIME2(0) NULL,
            last_synced_at DATETIME2(0) NULL,
            last_error_summary NVARCHAR(1024) NULL,
            sync_state NVARCHAR(50) NULL,  -- 'idle', 'in_progress', 'completed', 'failed'
            config_json NVARCHAR(MAX) NULL,  -- Additional config fields not in structured columns
            
            -- Audit
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_integrations_created_at DEFAULT SYSUTCDATETIME(),
            updated_at DATETIME2(0) NOT NULL CONSTRAINT DF_integrations_updated_at DEFAULT SYSUTCDATETIME(),
            created_by_engineer_id INT NULL,
            updated_by_engineer_id INT NULL
        );
    END;

    -- Ensure all columns exist (for idempotency)
    IF COL_LENGTH('dbo.integrations', 'integration_type') IS NULL
        ALTER TABLE dbo.integrations ADD integration_type NVARCHAR(50) NOT NULL CONSTRAINT DF_integrations_type DEFAULT 'github';
    
    IF COL_LENGTH('dbo.integrations', 'display_name') IS NULL
        ALTER TABLE dbo.integrations ADD display_name NVARCHAR(255) NOT NULL CONSTRAINT DF_integrations_display_name DEFAULT '';
    
    IF COL_LENGTH('dbo.integrations', 'status') IS NULL
        ALTER TABLE dbo.integrations ADD status NVARCHAR(50) NOT NULL CONSTRAINT DF_integrations_status_v2 DEFAULT 'ready';
    
    IF COL_LENGTH('dbo.integrations', 'enabled') IS NULL
        ALTER TABLE dbo.integrations ADD enabled BIT NOT NULL CONSTRAINT DF_integrations_enabled_v2 DEFAULT 1;
    
    IF COL_LENGTH('dbo.integrations', 'github_org') IS NULL
        ALTER TABLE dbo.integrations ADD github_org NVARCHAR(255) NULL;
    
    IF COL_LENGTH('dbo.integrations', 'github_project_number') IS NULL
        ALTER TABLE dbo.integrations ADD github_project_number INT NULL;
    
    IF COL_LENGTH('dbo.integrations', 'wrike_folder_id') IS NULL
        ALTER TABLE dbo.integrations ADD wrike_folder_id NVARCHAR(255) NULL;
    
    IF COL_LENGTH('dbo.integrations', 'wrike_webhook_url') IS NULL
        ALTER TABLE dbo.integrations ADD wrike_webhook_url NVARCHAR(1024) NULL;
    
    IF COL_LENGTH('dbo.integrations', 'ai_provider') IS NULL
        ALTER TABLE dbo.integrations ADD ai_provider NVARCHAR(100) NULL;
    
    IF COL_LENGTH('dbo.integrations', 'ai_model') IS NULL
        ALTER TABLE dbo.integrations ADD ai_model NVARCHAR(255) NULL;
    
    IF COL_LENGTH('dbo.integrations', 'ai_endpoint_url') IS NULL
        ALTER TABLE dbo.integrations ADD ai_endpoint_url NVARCHAR(1024) NULL;
    
    IF COL_LENGTH('dbo.integrations', 'ai_timeout_seconds') IS NULL
        ALTER TABLE dbo.integrations ADD ai_timeout_seconds INT NULL;
    
    IF COL_LENGTH('dbo.integrations', 'ai_temperature') IS NULL
        ALTER TABLE dbo.integrations ADD ai_temperature FLOAT NULL;
    
    IF COL_LENGTH('dbo.integrations', 'last_tested_at') IS NULL
        ALTER TABLE dbo.integrations ADD last_tested_at DATETIME2(0) NULL;
    
    IF COL_LENGTH('dbo.integrations', 'last_synced_at') IS NULL
        ALTER TABLE dbo.integrations ADD last_synced_at DATETIME2(0) NULL;
    
    IF COL_LENGTH('dbo.integrations', 'last_error_summary') IS NULL
        ALTER TABLE dbo.integrations ADD last_error_summary NVARCHAR(1024) NULL;
    
    IF COL_LENGTH('dbo.integrations', 'sync_state') IS NULL
        ALTER TABLE dbo.integrations ADD sync_state NVARCHAR(50) NULL;
    
    IF COL_LENGTH('dbo.integrations', 'config_json') IS NULL
        ALTER TABLE dbo.integrations ADD config_json NVARCHAR(MAX) NULL;
    
    IF COL_LENGTH('dbo.integrations', 'created_at') IS NULL
    BEGIN
        ALTER TABLE dbo.integrations
            ADD created_at DATETIME2(0) NOT NULL
                CONSTRAINT DF_integrations_created_at_v2 DEFAULT SYSUTCDATETIME();
    END;
    
    IF COL_LENGTH('dbo.integrations', 'updated_at') IS NULL
    BEGIN
        ALTER TABLE dbo.integrations
            ADD updated_at DATETIME2(0) NOT NULL
                CONSTRAINT DF_integrations_updated_at_v2 DEFAULT SYSUTCDATETIME();
    END;
    
    IF COL_LENGTH('dbo.integrations', 'created_by_engineer_id') IS NULL
        ALTER TABLE dbo.integrations ADD created_by_engineer_id INT NULL;
    
    IF COL_LENGTH('dbo.integrations', 'updated_by_engineer_id') IS NULL
        ALTER TABLE dbo.integrations ADD updated_by_engineer_id INT NULL;

    -- Add foreign keys for integrations audit columns
    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_integrations_created_by_engineer'
    )
    BEGIN
        ALTER TABLE dbo.integrations
            ADD CONSTRAINT FK_integrations_created_by_engineer
                FOREIGN KEY (created_by_engineer_id) REFERENCES dbo.engineers(id);
    END;

    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_integrations_updated_by_engineer'
    )
    BEGIN
        ALTER TABLE dbo.integrations
            ADD CONSTRAINT FK_integrations_updated_by_engineer
                FOREIGN KEY (updated_by_engineer_id) REFERENCES dbo.engineers(id);
    END;

    -- Create indexes on integrations
    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_integrations_type_enabled' AND object_id = OBJECT_ID('dbo.integrations')
    )
        CREATE INDEX IX_integrations_type_enabled ON dbo.integrations(integration_type, enabled);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_integrations_created_at' AND object_id = OBJECT_ID('dbo.integrations')
    )
        CREATE INDEX IX_integrations_created_at ON dbo.integrations(created_at DESC);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_integrations_updated_at' AND object_id = OBJECT_ID('dbo.integrations')
    )
        CREATE INDEX IX_integrations_updated_at ON dbo.integrations(updated_at DESC);

    -- Create integration_secret_values table
    -- Stores credentials/secrets as key/value rows with encryption and masking support
    IF OBJECT_ID('dbo.integration_secret_values', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.integration_secret_values (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            integration_id INT NOT NULL,
            field_key NVARCHAR(100) NOT NULL,  -- e.g., 'api_key', 'access_token', 'token', 'webhook_secret'
            encrypted_value NVARCHAR(MAX) NOT NULL,  -- Encrypted secret value (plaintext during save, encrypted at rest)
            masked_value NVARCHAR(255) NULL,  -- e.g., 'ghp_xxx...abcd' for display purposes
            value_type NVARCHAR(50) NULL,  -- 'api_key', 'token', 'password', 'url', 'bearer_token', etc.
            is_secret BIT NOT NULL CONSTRAINT DF_integration_secret_values_is_secret DEFAULT 1,
            created_at DATETIME2(0) NOT NULL CONSTRAINT DF_integration_secret_values_created_at DEFAULT SYSUTCDATETIME(),
            updated_at DATETIME2(0) NOT NULL CONSTRAINT DF_integration_secret_values_updated_at DEFAULT SYSUTCDATETIME()
        );
    END;

    -- Ensure all columns exist (for idempotency)
    IF COL_LENGTH('dbo.integration_secret_values', 'integration_id') IS NULL
        ALTER TABLE dbo.integration_secret_values ADD integration_id INT NOT NULL CONSTRAINT DF_integration_secret_values_integration_id DEFAULT 0;
    
    IF COL_LENGTH('dbo.integration_secret_values', 'field_key') IS NULL
        ALTER TABLE dbo.integration_secret_values ADD field_key NVARCHAR(100) NOT NULL CONSTRAINT DF_integration_secret_values_field_key DEFAULT '';
    
    IF COL_LENGTH('dbo.integration_secret_values', 'encrypted_value') IS NULL
        ALTER TABLE dbo.integration_secret_values ADD encrypted_value NVARCHAR(MAX) NOT NULL CONSTRAINT DF_integration_secret_values_encrypted_value DEFAULT '';
    
    IF COL_LENGTH('dbo.integration_secret_values', 'masked_value') IS NULL
        ALTER TABLE dbo.integration_secret_values ADD masked_value NVARCHAR(255) NULL;
    
    IF COL_LENGTH('dbo.integration_secret_values', 'value_type') IS NULL
        ALTER TABLE dbo.integration_secret_values ADD value_type NVARCHAR(50) NULL;
    
    IF COL_LENGTH('dbo.integration_secret_values', 'is_secret') IS NULL
        ALTER TABLE dbo.integration_secret_values ADD is_secret BIT NOT NULL CONSTRAINT DF_integration_secret_values_is_secret_v2 DEFAULT 1;
    
    IF COL_LENGTH('dbo.integration_secret_values', 'created_at') IS NULL
    BEGIN
        ALTER TABLE dbo.integration_secret_values
            ADD created_at DATETIME2(0) NOT NULL
                CONSTRAINT DF_integration_secret_values_created_at_v2 DEFAULT SYSUTCDATETIME();
    END;
    
    IF COL_LENGTH('dbo.integration_secret_values', 'updated_at') IS NULL
    BEGIN
        ALTER TABLE dbo.integration_secret_values
            ADD updated_at DATETIME2(0) NOT NULL
                CONSTRAINT DF_integration_secret_values_updated_at_v2 DEFAULT SYSUTCDATETIME();
    END;

    -- Add foreign key from integration_secret_values to integrations
    IF NOT EXISTS (
        SELECT 1
        FROM sys.foreign_keys
        WHERE name = 'FK_integration_secret_values_integration'
    )
    BEGIN
        ALTER TABLE dbo.integration_secret_values
            ADD CONSTRAINT FK_integration_secret_values_integration
                FOREIGN KEY (integration_id) REFERENCES dbo.integrations(id) ON DELETE CASCADE;
    END;

    -- Create indexes on integration_secret_values
    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_integration_secret_values_integration_id' AND object_id = OBJECT_ID('dbo.integration_secret_values')
    )
        CREATE INDEX IX_integration_secret_values_integration_id ON dbo.integration_secret_values(integration_id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'UX_integration_secret_values_integration_key' AND object_id = OBJECT_ID('dbo.integration_secret_values')
    )
        CREATE UNIQUE INDEX UX_integration_secret_values_integration_key 
            ON dbo.integration_secret_values(integration_id, field_key);

    COMMIT TRANSACTION;
    PRINT 'Migration 011_integrations_hub completed successfully.';
END TRY
BEGIN CATCH
    ROLLBACK TRANSACTION;
    DECLARE @ErrorMessage NVARCHAR(4000) = ERROR_MESSAGE();
    DECLARE @ErrorLine INT = ERROR_LINE();
    PRINT 'Error on line ' + CAST(@ErrorLine AS NVARCHAR(10)) + ': ' + @ErrorMessage;
    THROW;
END CATCH;
GO

/*
  008_app_settings_theme.sql
  Global app settings store for theme selection.
*/

IF OBJECT_ID('dbo.app_settings', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.app_settings (
        setting_key NVARCHAR(100) NOT NULL CONSTRAINT PK_app_settings PRIMARY KEY,
        setting_value NVARCHAR(4000) NULL,
        updated_at DATETIME2(0) NOT NULL CONSTRAINT DF_app_settings_updated_at DEFAULT SYSUTCDATETIME(),
        updated_by_engineer_id INT NULL
    );
END;
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.foreign_keys
    WHERE name = 'FK_app_settings_updated_by_engineer'
)
BEGIN
    ALTER TABLE dbo.app_settings
        ADD CONSTRAINT FK_app_settings_updated_by_engineer
            FOREIGN KEY (updated_by_engineer_id) REFERENCES dbo.engineers(id);
END;
GO

IF NOT EXISTS (SELECT 1 FROM dbo.app_settings WHERE setting_key = 'active_theme')
BEGIN
    INSERT INTO dbo.app_settings (setting_key, setting_value)
    VALUES ('active_theme', 'classic');
END;
GO

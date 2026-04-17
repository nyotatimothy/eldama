SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;

/*
  Persist generated AI summaries for stakeholder views.
*/

BEGIN TRY
    BEGIN TRANSACTION;

    IF OBJECT_ID('dbo.stakeholder_view_summaries', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.stakeholder_view_summaries (
            id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
            stakeholder_id INT NOT NULL,
            view_id INT NOT NULL,
            summary_text NVARCHAR(MAX) NOT NULL,
            summary_source NVARCHAR(50) NOT NULL,
            context_json NVARCHAR(MAX) NULL,
            generated_at DATETIME2(0) NOT NULL CONSTRAINT DF_stakeholder_view_summaries_generated_at DEFAULT SYSUTCDATETIME()
        );
    END;

    IF NOT EXISTS (
        SELECT 1 FROM sys.foreign_keys
        WHERE name = 'FK_stakeholder_view_summaries_stakeholder'
    )
        ALTER TABLE dbo.stakeholder_view_summaries
            ADD CONSTRAINT FK_stakeholder_view_summaries_stakeholder
                FOREIGN KEY (stakeholder_id) REFERENCES dbo.stakeholders(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.foreign_keys
        WHERE name = 'FK_stakeholder_view_summaries_view'
    )
        ALTER TABLE dbo.stakeholder_view_summaries
            ADD CONSTRAINT FK_stakeholder_view_summaries_view
                FOREIGN KEY (view_id) REFERENCES dbo.stakeholder_dashboard_views(id);

    IF NOT EXISTS (
        SELECT 1 FROM sys.indexes
        WHERE name = 'IX_stakeholder_view_summaries_lookup' AND object_id = OBJECT_ID('dbo.stakeholder_view_summaries')
    )
        CREATE INDEX IX_stakeholder_view_summaries_lookup
            ON dbo.stakeholder_view_summaries(stakeholder_id, view_id, generated_at DESC);

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0
        ROLLBACK TRANSACTION;
    THROW;
END CATCH;

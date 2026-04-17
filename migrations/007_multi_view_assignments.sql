/*
  007_multi_view_assignments.sql
  Allow one stakeholder to be assigned to multiple dashboard views.
*/

IF OBJECT_ID('dbo.stakeholder_dashboard_assignments', 'U') IS NOT NULL
BEGIN
    IF EXISTS (
        SELECT 1
        FROM sys.key_constraints
        WHERE name = 'PK_stakeholder_dashboard_assignments'
          AND parent_object_id = OBJECT_ID('dbo.stakeholder_dashboard_assignments')
    )
    BEGIN
        ALTER TABLE dbo.stakeholder_dashboard_assignments
            DROP CONSTRAINT PK_stakeholder_dashboard_assignments;
    END

    IF NOT EXISTS (
        SELECT 1
        FROM sys.key_constraints
        WHERE name = 'PK_stakeholder_dashboard_assignments'
          AND parent_object_id = OBJECT_ID('dbo.stakeholder_dashboard_assignments')
    )
    BEGIN
        ALTER TABLE dbo.stakeholder_dashboard_assignments
            ADD CONSTRAINT PK_stakeholder_dashboard_assignments
                PRIMARY KEY (stakeholder_id, view_id);
    END
END;
GO

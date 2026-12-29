from django.db import migrations


# Одна запись на оба дерева. UPDATE удерживает блокировку до конца транзакции.
# При REPEATABLE READ устаревший снимок получит ошибку сериализации.
LOCK = """
CREATE TABLE catalog_tree_lock (
    singleton boolean PRIMARY KEY CHECK (singleton)
);

CREATE FUNCTION catalog_lock_tree() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO catalog_tree_lock VALUES (true)
    ON CONFLICT (singleton) DO UPDATE SET singleton = true;
    RETURN NULL;
END;
$$;
"""


def protect_tree(table):
    # AFTER видит все строки массовой операции. UNION завершает обход и при цикле.
    return migrations.RunSQL(
        f"""
        CREATE TRIGGER lock_tree BEFORE INSERT OR UPDATE OF parent_id, id ON {table}
        FOR EACH STATEMENT EXECUTE FUNCTION catalog_lock_tree();

        CREATE FUNCTION {table}_check_cycle() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (
                WITH RECURSIVE ancestors(id) AS (
                    SELECT NEW.parent_id
                    UNION
                    SELECT node.parent_id FROM {table} AS node
                    JOIN ancestors ON node.id = ancestors.id
                )
                SELECT 1 FROM ancestors WHERE id = NEW.id
            ) THEN
                RAISE EXCEPTION 'Cycle in {table} at id %', NEW.id
                    USING ERRCODE = '23514', CONSTRAINT = '{table}_cycle';
            END IF;
            RETURN NULL;
        END;
        $$;

        CREATE TRIGGER check_cycle AFTER INSERT OR UPDATE OF parent_id, id ON {table}
        FOR EACH ROW WHEN (NEW.parent_id IS NOT NULL)
        EXECUTE FUNCTION {table}_check_cycle();
        """,
        f"""
        DROP TRIGGER check_cycle ON {table};
        DROP FUNCTION {table}_check_cycle();
        DROP TRIGGER lock_tree ON {table};
        """,
    )


class Migration(migrations.Migration):
    dependencies = [("catalog", "0001_initial")]

    operations = [
        migrations.RunSQL(
            """
            ALTER TABLE catalog_folder ADD CONSTRAINT folder_parent_project
            FOREIGN KEY (project_id, parent_id) REFERENCES catalog_folder (project_id, id)
            DEFERRABLE INITIALLY IMMEDIATE;
            """,
            "ALTER TABLE catalog_folder DROP CONSTRAINT folder_parent_project;",
        ),
        migrations.RunSQL(
            LOCK, "DROP FUNCTION catalog_lock_tree(); DROP TABLE catalog_tree_lock;",
        ),
        protect_tree("catalog_projectgroup"),
        protect_tree("catalog_folder"),
    ]

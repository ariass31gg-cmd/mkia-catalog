from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier

from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from .models import Category, Folder, Project, ProjectGroup
from .names import name_key


def project(name, group=None):
    return Project.objects.create(name=name, group=group, created_at=timezone.now())


class CatalogTests(TestCase):
    @contextmanager
    def rejected(self, constraint):
        with self.assertRaises(IntegrityError) as error, transaction.atomic():
            yield
        self.assertEqual(error.exception.__cause__.diag.constraint_name, constraint)

    def test_category_path(self):
        parent = None
        for level in range(1, 6):
            code = "012345"[:level + 1]
            parent = Category.objects.create(
                code=code, level=level, parent=parent, revision="test-01",
                name=" Узел ", alternatives="", source_lines="007,009",
            )
        leaf = Category.objects.get(pk="012345")
        self.assertEqual(leaf.parent.code, "01234")
        self.assertEqual(leaf.level, 5)
        self.assertEqual(leaf.revision, "test-01")
        self.assertEqual(leaf.name, " Узел ")
        self.assertEqual(leaf.alternatives, "")
        self.assertIsNone(leaf.status)
        self.assertEqual(leaf.source_lines, "007,009")
        with self.rejected("catalog_category_pkey"):
            Category.objects.create(code="01", level=1, revision="test-02", name="Другой")

    def test_category_constraints(self):
        Category.objects.create(code="01", level=1, revision="test", name="Корень")
        for code, level, parent, constraint in [
            ("0", 0, None, "category_code_level"),
            ("０1", 1, None, "category_code_level"),
            ("012", 3, "01", "category_code_level"),
            ("02", 1, "01", "category_parent_prefix"),
            ("012", 2, None, "category_parent_prefix"),
            ("023", 2, "01", "category_parent_prefix"),
        ]:
            with self.subTest(code=code, level=level), self.rejected(constraint):
                Category.objects.create(
                    code=code, level=level, parent_id=parent, revision="test", name="Узел",
                )
        with self.rejected("category_revision_required"):
            Category.objects.filter(pk="01").update(revision="  ")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Category.objects.create(
                code="023", level=2, parent_id="02", revision="test", name="Узел",
            )
            connection.check_constraints()

    def test_project_global_name(self):
        group = ProjectGroup.objects.create(name="Группа")
        root = project("Alpha")
        with self.rejected("project_name"):
            project("alpha", group)
        other = project("Проект", group)
        project("проект")
        self.assertEqual(Project.objects.get(group=group).pk, other.pk)
        root.refresh_from_db()
        self.assertIsNone(root.group)
        self.assertEqual(root.description, "")
        self.assertTrue(timezone.is_aware(root.created_at))

    def test_names_and_moves(self):
        self.assertEqual(name_key(" АБЯ-Alpha "), " АБЯ-alpha ")
        self.assertNotEqual(name_key("Папка"), name_key("папка"))
        for model, prefix, scope in [
            (ProjectGroup, "project_group", {}),
            (Folder, "folder", {"project": project("One")}),
        ]:
            with self.subTest(model=model):
                left = model.objects.create(name="Alpha", **scope)
                with self.rejected(f"{prefix}_root_name"):
                    model.objects.create(name="alpha", **scope)
                right = model.objects.create(name="Папка", **scope)
                model.objects.create(name="папка", **scope)
                model.objects.create(name="Alpha", parent=left, **scope)
                child = model.objects.create(name="alpha", parent=right, **scope)
                with self.rejected(f"{prefix}_sibling_name"):
                    model.objects.create(name="ALPHA", parent=left, **scope)
                with self.rejected(f"{prefix}_sibling_name"):
                    model.objects.filter(pk=child.pk).update(parent=left)
                with self.rejected(f"{prefix}_root_name"):
                    model.objects.filter(pk=child.pk).update(parent=None)
                child.refresh_from_db()
                self.assertEqual(child.parent, right)
                model.objects.filter(pk=child.pk).update(name="Папка", parent=left)
                model.objects.create(name="папка", parent=right, **scope)
                model.objects.filter(pk=child.pk).update(parent=right)
                child.refresh_from_db()
                self.assertEqual((child.parent, child.name), (right, "Папка"))
        Folder.objects.create(name="alpha", project=project("Two"))

    def test_folder_project_fk(self):
        one, two = project("One"), project("Two")
        root = Folder.objects.create(project=one, name="Root")
        child = Folder.objects.create(project=one, name="Child", parent=root)
        with self.rejected("folder_parent_project"), connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO catalog_folder (project_id, parent_id, name) VALUES (%s, %s, %s)",
                [two.pk, root.pk, "Foreign"],
            )
        with self.rejected("folder_parent_project"):
            Folder.objects.filter(pk=root.pk).update(project=two)
        with self.rejected("folder_parent_project"):
            Folder.objects.filter(pk=child.pk).update(parent_id=-1)
        self.assertCountEqual(
            Folder.objects.values_list("project_id", "parent_id"),
            [(one.pk, None), (one.pk, root.pk)],
        )

    def test_deferred_subtree_move(self):
        one, two = project("One"), project("Two")
        root = Folder.objects.create(project=one, name="Root")
        child = Folder.objects.create(project=one, name="Child", parent=root)
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS folder_parent_project DEFERRED")
            Folder.objects.filter(pk=root.pk).update(project=two)
            Folder.objects.filter(pk=child.pk).update(project=two)
            cursor.execute("SET CONSTRAINTS folder_parent_project IMMEDIATE")
        child.refresh_from_db()
        self.assertEqual((child.project, child.parent.project), (two, two))

    def test_cycles(self):
        for model, prefix, scope in [
            (ProjectGroup, "project_group", {}),
            (Folder, "folder", {"project": project("One")}),
        ]:
            with self.subTest(model=model):
                root = model.objects.create(name="Root", **scope)
                middle = model.objects.create(name="Middle", parent=root, **scope)
                leaf = model.objects.create(name="Leaf", parent=middle, **scope)
                with self.rejected(f"{prefix}_not_self"):
                    model.objects.filter(pk=root.pk).update(parent=root)
                with self.rejected(f"{model._meta.db_table}_cycle"):
                    model.objects.filter(pk=root.pk).update(parent=leaf)
                with self.rejected(f"{model._meta.db_table}_cycle"):
                    model.objects.bulk_create([
                        model(id=101, parent_id=102, name="A", **scope),
                        model(id=102, parent_id=101, name="B", **scope),
                    ])
                self.assertCountEqual(
                    model.objects.values_list("id", "parent_id"),
                    [(root.pk, None), (middle.pk, root.pk), (leaf.pk, middle.pk)],
                )


class ConcurrentTreeTests(TransactionTestCase):
    def race(self, model, **scope):
        a = model.objects.create(name="A", **scope).pk
        b = model.objects.create(name="B", **scope).pk
        start = Barrier(2, timeout=10)

        def move(child, parent):
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute("SET LOCAL statement_timeout = '10s'")
                    cursor.execute("SELECT pg_backend_pid()")
                    pid = cursor.fetchone()[0]
                    start.wait()
                    model.objects.filter(pk=child).update(parent_id=parent)
                return pid, child, None
            except IntegrityError as error:
                return pid, child, error.__cause__.diag.constraint_name
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            moves = [pool.submit(move, a, b), pool.submit(move, b, a)]
            results = [move_result.result() for move_result in moves]
        self.assertNotEqual(results[0][0], results[1][0])
        self.assertCountEqual(
            [error for _, _, error in results], [None, f"{model._meta.db_table}_cycle"],
        )
        winner = next(child for _, child, error in results if error is None)
        parent = b if winner == a else a
        connection.close()
        self.assertCountEqual(
            model.objects.values_list("id", "parent_id"), [(winner, parent), (parent, None)],
        )

    def test_folders(self):
        self.race(Folder, project=project("Race"))

    def test_groups(self):
        self.race(ProjectGroup)

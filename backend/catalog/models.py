from django.db import models
from django.db.models import F, Q, Value
from django.db.models.functions import Collate, Left, Length

from .names import NAME_TRANSLATION


def name_expression():
    return Collate(
        models.Func(
            "name", *map(Value, NAME_TRANSLATION),
            function="translate", output_field=models.TextField(),
        ),
        "C",
    )


def tree_constraints(prefix, *scope):
    return [
        models.CheckConstraint(
            condition=~Q(parent=F("id")), name=f"{prefix}_not_self",
        ),
        models.UniqueConstraint(
            *scope, name_expression(), condition=Q(parent__isnull=True),
            name=f"{prefix}_root_name",
        ),
        models.UniqueConstraint(
            *scope, "parent", name_expression(), condition=Q(parent__isnull=False),
            name=f"{prefix}_sibling_name",
        ),
    ]


class Category(models.Model):
    code = models.CharField(max_length=6, primary_key=True, db_collation="C")
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT,
        related_name="children", db_index=False,
    )
    level = models.SmallIntegerField()
    revision = models.TextField()
    name = models.TextField()
    alternatives = models.TextField(null=True, blank=True)
    status = models.TextField(null=True, blank=True)
    source_lines = models.TextField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["parent", "code"], name="category_children")]
        constraints = [
            models.CheckConstraint(
                condition=Q(code__regex=r"^[0-9]{2,6}$", level=Length("code") - 1),
                name="category_code_level",
            ),
            models.CheckConstraint(
                condition=(
                    Q(level=1, parent__isnull=True)
                    | Q(level__gt=1, parent__isnull=False, parent=Left("code", F("level")))
                ),
                name="category_parent_prefix",
            ),
            models.CheckConstraint(
                condition=Q(revision__regex=r"\S"), name="category_revision_required",
            ),
        ]


class ProjectGroup(models.Model):
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children",
    )
    name = models.TextField()

    class Meta:
        constraints = tree_constraints("project_group")


class Project(models.Model):
    group = models.ForeignKey(ProjectGroup, null=True, blank=True, on_delete=models.PROTECT)
    name = models.TextField()
    description = models.TextField(blank=True)
    created_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(name_expression(), name="project_name")]


class Folder(models.Model):
    project = models.ForeignKey(Project, on_delete=models.PROTECT)
    # Составной внешний ключ с project_id задаёт миграция 0002.
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT,
        related_name="children", db_constraint=False,
    )
    name = models.TextField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["project", "id"], name="folder_project_id"),
            *tree_constraints("folder", "project"),
        ]
